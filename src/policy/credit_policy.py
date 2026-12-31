"""Política de crédito: a única parte do sistema que decide limite e score.

Funções puras sobre um objeto congelado e versionado: sem banco, sem relógio, sem idioma e
sem modelo de linguagem. A mesma entrada dá sempre a mesma saída, e é isso que permite
simular sem gravar, explicar uma decisão antiga e testar a regra por propriedade.

A base é a fórmula do desafio, sem alteração: a tabela de teto por score, os pesos da
entrevista e a combinação de 60% histórico com 40% entrevista. Por cima dela, três proteções
que a fórmula sozinha não tem, porque a entrevista é declarada e ninguém confere:

1. a combinação parte do score de base (seed ou cadastro), nunca do score já combinado:
   repetir as mesmas respostas não soma nada;
2. uma entrevista conta a cada 30 dias;
3. um aumento que só existe por causa de uma declaração implausível, ou que saltou mais de
   50%, ou que passa de 5 vezes a renda declarada, vai para uma pessoa em vez de ser aprovado.

Mudar qualquer número daqui é uma versão nova: a decisão gravada guarda `policy_version`, e
uma versão que muda de conteúdo deixa de dizer com que regra o cliente foi avaliado.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import Literal

POLICY_VERSION = "2027.1"

MIN_SCORE = 0
MAX_SCORE = 1000
MAX_DEPENDENTS = 20

# O desfecho de um pedido de limite e, na entrevista, se ela contou para o score.
RequestOutcome = Literal["approved", "already_covered", "pending_review", "denied"]
Outcome = Literal[
    "approved", "already_covered", "pending_review", "denied", "scored", "recorded_only"
]
LimitStanding = Literal["below_ceiling", "at_ceiling", "above_ceiling"]
EmploymentType = Literal[
    "CLT", "FORMAL", "PUBLICO", "APOSENTADO", "AUTONOMO", "MEI", "DESEMPREGADO"
]
AmericanEmploymentType = Literal[
    "FULL_TIME", "PART_TIME", "SELF_EMPLOYED", "RETIRED", "OTHER_INCOME", "NO_INCOME"
]
# O que uma rota aceita. Qual deles vale para o cliente quem diz é a política do país dele.
EmploymentCode = Literal[EmploymentType, AmericanEmploymentType]

# Regras: qual ramo da política decidiu. Aparecem no recibo e no trace.
RULE_ALREADY_COVERED = "R0-ALREADY-COVERED"
RULE_WITHIN_CEILING = "R1-WITHIN-CEILING"
RULE_REVIEW_BAND = "R2-REVIEW-BAND"
RULE_DECLARED_DATA = "R3-DECLARED-DATA-REVIEW"
RULE_ABOVE_CEILING = "R4-ABOVE-CEILING"
RULE_DECREASE = "D1-CUSTOMER-DECREASE"
RULE_INTERVIEW_SCORED = "I1-INTERVIEW-SCORED"
RULE_INTERVIEW_COOLDOWN = "I2-INTERVIEW-COOLDOWN"

# Sinais de que a declaração precisa de uma pessoa olhando. São fatos aritméticos sobre o que
# o cliente disse, não uma acusação nem um "score de fraude".
FLAG_INCOME_IMPLAUSIBLE = "DECLARED_INCOME_IMPLAUSIBLE"
FLAG_EXPENSES_IMPLAUSIBLE = "DECLARED_EXPENSES_IMPLAUSIBLE"
FLAG_INCOME_JUMP = "DECLARED_INCOME_JUMP"
FLAG_LATEST_LOWER = "LATEST_ANSWERS_LOWER"
DECLARATION_FLAGS = (
    FLAG_INCOME_IMPLAUSIBLE,
    FLAG_EXPENSES_IMPLAUSIBLE,
    FLAG_INCOME_JUMP,
    FLAG_LATEST_LOWER,
)

# Pedidos que terminaram por um ato do cliente. Não houve recusa: não há o que contestar nem o
# que contornar.
CLOSED_BY_CUSTOMER = frozenset(
    {"WITHDRAWN_BY_CUSTOMER", "SUPERSEDED_BY_DECREASE", "SUPERSEDED_BY_INCREASE"}
)


@dataclass(frozen=True)
class FinancialProfile:
    """O que o cliente declara na entrevista."""

    renda_mensal: Decimal
    tipo_emprego: str
    despesas: Decimal
    # Nulo onde a pergunta não é feita: um zero seria uma resposta que ninguém deu.
    num_dependentes: int | None
    tem_dividas: bool


@dataclass(frozen=True)
class Declaration:
    """A entrevista que sustenta o score de hoje e os alertas levantados desde ela."""

    profile: FinancialProfile
    flags: tuple[str, ...] = ()
    declared_at: datetime | None = None


@dataclass(frozen=True)
class ScoreBand:
    score_min: int
    score_max: int
    limit: Decimal


@dataclass(frozen=True)
class InterviewPoints:
    """Pontos de cada fator da entrevista, na escala original do desafio."""

    income: Decimal
    employment: int
    dependents: int
    debts: int
    total: int


@dataclass(frozen=True)
class Evaluation:
    outcome: Outcome
    rule_id: str
    reason_codes: tuple[str, ...]
    ceiling: Decimal


def _band(score_min: int, score_max: int, limit: str) -> ScoreBand:
    return ScoreBand(score_min, score_max, Decimal(limit))


@dataclass(frozen=True)
class CreditPolicy:
    version: str = POLICY_VERSION

    # ------------------------------------------------------- base do desafio

    # A tabela de `score_limite.csv`. Fica aqui, e não só no banco, porque sem ela
    # `policy_version` não identificaria a regra. O seed recusa subir se as duas divergirem.
    bands: tuple[ScoreBand, ...] = (
        _band(0, 299, "500.00"),
        _band(300, 399, "1000.00"),
        _band(400, 499, "3000.00"),
        _band(500, 599, "5000.00"),
        _band(600, 699, "8000.00"),
        _band(700, 799, "15000.00"),
        _band(800, 899, "25000.00"),
        _band(900, 1000, "50000.00"),
    )

    income_weight: int = 30
    # Sem o teto, uma renda de R$ 1.000.000 com R$ 0 de despesa estouraria os outros fatores.
    income_points_max: int = 400
    # O peso mede o quanto a renda é previsível, não o prestígio do vínculo. Aposentadoria não
    # existe na tabela do desafio e entra com o peso máximo por dois motivos: o benefício do
    # INSS é vitalício, mais estável que qualquer emprego, e dar menos pontos a quem se
    # aposentou seria discriminar por idade.
    employment_points: Mapping[str, int] = field(
        default_factory=lambda: MappingProxyType(
            {
                "CLT": 300,
                "FORMAL": 300,
                "PUBLICO": 300,
                "APOSENTADO": 300,
                "AUTONOMO": 200,
                "MEI": 200,
                "DESEMPREGADO": 0,
            }
        )
    )
    # Índice = número de dependentes; de três em diante vale o último.
    dependents_points: tuple[int, ...] = (100, 80, 60, 30)
    debt_free_points: int = 100
    in_debt_points: int = -100

    # Pesos em décimos (0,6 e 0,4): em inteiros a combinação é exata, e a conta inversa das
    # contrafactuais também.
    history_weight: int = 6
    interview_weight: int = 4

    # Acima do teto e até 1,5x dele, com histórico suficiente, quem decide é uma pessoa.
    review_multiplier: Decimal = Decimal("1.5")
    review_min_score: int = 600
    # Até onde vai a alçada de quem analisa, em vezes o teto de hoje.
    analyst_multiplier: Decimal = Decimal("3")

    # -------------------------------------------------------------- proteções

    interview_cooldown: timedelta = timedelta(days=30)
    # Abaixo de R$ 100 costuma ser "3" no lugar de "3 mil". Sem o piso, R$ 14 de renda e zero
    # de despesa valiam mais pontos que R$ 50.000 com R$ 20.000 de despesa.
    min_plausible_income: Decimal = Decimal("100")
    max_plausible_income: Decimal = Decimal("50000")
    # O fator renda já satura quando a despesa é 7,5% da renda. Declarar menos de 5% não rende
    # ponto nenhum a quem responde de verdade; é o formato de quem deixou em branco.
    min_expense_ratio: Decimal = Decimal("0.05")
    max_income_jump: Decimal = Decimal("1.5")
    # A fórmula só olha a proporção entre renda e despesa. Este é o ponto em que o valor
    # absoluto da renda conta.
    max_limit_per_income: int = 5

    # ---------------------------------------------------------------- faixas

    def band_for(self, score: int) -> ScoreBand:
        clamped = max(MIN_SCORE, min(MAX_SCORE, score))
        return next(b for b in self.bands if b.score_min <= clamped <= b.score_max)

    def ceiling_for(self, score: int) -> Decimal:
        """Teto de limite que o score sustenta."""
        return self.band_for(score).limit

    def next_band(self, score: int) -> ScoreBand | None:
        return next((b for b in self.bands if b.score_min > score), None)

    def min_score_for(self, amount: Decimal) -> int | None:
        """Menor score cujo teto cobre o valor. `None` quando nenhum cobre."""
        return next((b.score_min for b in self.bands if b.limit >= amount), None)

    def min_score_for_review(self, amount: Decimal) -> int | None:
        """Menor score que leva o valor para análise humana em vez de negar."""
        return next(
            (
                max(b.score_min, self.review_min_score)
                for b in self.bands
                if b.score_max >= self.review_min_score
                and b.limit * self.review_multiplier >= amount
            ),
            None,
        )

    def review_limit(self, score: int) -> Decimal | None:
        """O maior valor que vai direto para uma pessoa. `None` se o score não chega a isso."""
        if score < self.review_min_score:
            return None
        return self.ceiling_for(score) * self.review_multiplier

    def analyst_authority(self, score: int) -> Decimal:
        """O maior valor que uma pessoa pode aprovar para este score."""
        return self.ceiling_for(score) * self.analyst_multiplier

    def standing(self, score: int, current_limit: Decimal) -> LimitStanding:
        """Onde o limite está em relação ao teto de hoje.

        "Acima" acontece: o score caiu depois, ou uma pessoa aprovou além do teto. Não é reduzido sozinho.
        """
        ceiling = self.ceiling_for(score)
        if current_limit < ceiling:
            return "below_ceiling"
        return "at_ceiling" if current_limit == ceiling else "above_ceiling"

    # ------------------------------------------------------------ entrevista

    @property
    def interview_points_max(self) -> int:
        return (
            self.income_points_max
            + max(self.employment_points.values())
            + max(self.dependents_points)
            + self.debt_free_points
        )

    @property
    def asks_dependents(self) -> bool:
        """Uma tabela só de zeros é a do país em que essa pergunta não existe."""
        return any(self.dependents_points)

    def interview_points(self, profile: FinancialProfile) -> InterviewPoints:
        """Fórmula do desafio, com a contribuição de cada fator separada."""
        # Multiplicar antes de dividir mantém exato o que é exato: 1/3 * 30 daria 9,99.
        ratio = profile.renda_mensal * self.income_weight / (profile.despesas + 1)
        income = min(ratio, Decimal(self.income_points_max))
        employment = self.employment_points[profile.tipo_emprego.upper()]
        dependents = self.dependents_points[
            min(profile.num_dependentes or 0, len(self.dependents_points) - 1)
        ]
        debts = self.in_debt_points if profile.tem_dividas else self.debt_free_points
        total = int(income + employment + dependents + debts)
        return InterviewPoints(
            income=income,
            employment=employment,
            dependents=dependents,
            debts=debts,
            total=max(MIN_SCORE, min(MAX_SCORE, total)),
        )

    def blend(self, base_score: int, interview_total: int) -> int:
        """60% do histórico e 40% da entrevista, sempre a partir do score de base."""
        tenths = self.history_weight * base_score + self.interview_weight * interview_total
        return max(MIN_SCORE, min(MAX_SCORE, (tenths + 5) // 10))

    def score_after(self, base_score: int, profile: FinancialProfile) -> int:
        return self.blend(base_score, self.interview_points(profile).total)

    def best_interview_score(self, base_score: int) -> int:
        """O score da melhor entrevista possível. Pode ser menor que o atual."""
        return self.blend(base_score, self.interview_points_max)

    def interview_points_needed(self, base_score: int, target_score: int) -> int:
        """Menor resultado de entrevista que leva a base até o score alvo.

        É a inversa exata de `blend`. Pode passar do máximo possível: quem chama compara com
        `interview_points_max` para saber se o alvo é alcançável.
        """
        missing = 10 * target_score - 5 - self.history_weight * base_score
        return max(0, -(-missing // self.interview_weight))

    def interview_can_raise(self, *, score: int, base_score: int, current_limit: Decimal) -> bool:
        """Só vale oferecer a entrevista a quem ela pode ajudar.

        Um cliente com score 920 e limite no topo da tabela só tem a perder com ela.
        """
        best = self.ceiling_for(self.best_interview_score(base_score))
        return best > max(self.ceiling_for(score), current_limit)

    def declaration_flags(
        self, profile: FinancialProfile, previous_income: Decimal | None = None
    ) -> tuple[str, ...]:
        """O que, nesta declaração, pede a conferência de uma pessoa."""
        income = profile.renda_mensal
        flags: list[str] = []
        if income > self.max_plausible_income or 0 < income < self.min_plausible_income:
            flags.append(FLAG_INCOME_IMPLAUSIBLE)
        if income > 0 and profile.despesas < income * self.min_expense_ratio:
            flags.append(FLAG_EXPENSES_IMPLAUSIBLE)
        if previous_income is not None and income > previous_income * self.max_income_jump:
            flags.append(FLAG_INCOME_JUMP)
        return tuple(flags)

    def undercuts(self, *, score: int, base_score: int, profile: FinancialProfile) -> bool:
        """Se estas respostas sustentariam um teto menor que o de hoje.

        Importa para uma entrevista que não conta: o score segue apoiado na anterior, que o
        próprio cliente acabou de desmentir.
        """
        latest = self.ceiling_for(self.score_after(base_score, profile))
        return latest < self.ceiling_for(score)


CREDIT_POLICY = CreditPolicy()


def evaluate_increase(
    score: int,
    current_limit: Decimal,
    requested: Decimal,
    *,
    base_score: int | None = None,
    declaration: Declaration | None = None,
    policy: CreditPolicy = CREDIT_POLICY,
) -> Evaluation:
    """Decide um pedido de aumento.

    `base_score` e `declaration` só importam para as proteções: sem eles, a decisão é a da
    tabela do desafio.
    """
    ceiling = policy.ceiling_for(score)

    if requested <= current_limit:
        return Evaluation("already_covered", RULE_ALREADY_COVERED, ("ALREADY_COVERED",), ceiling)

    flags = declaration.flags if declaration else ()

    if requested <= ceiling:
        concerns = _declared_data_concerns(score, base_score, requested, declaration, policy)
        if concerns:
            return Evaluation("pending_review", RULE_DECLARED_DATA, concerns, ceiling)
        return Evaluation("approved", RULE_WITHIN_CEILING, ("WITHIN_CEILING",), ceiling)

    if score < policy.review_min_score:
        # Vale para qualquer valor: dizer que "até 1,5x o teto iria para análise" a quem não tem
        # score para isso seria explicar a recusa com uma regra que não se aplica a ele.
        why = "SCORE_BELOW_REVIEW_MINIMUM"
    elif requested <= ceiling * policy.review_multiplier:
        codes = ("ABOVE_CEILING", "WITHIN_REVIEW_BAND", *flags)
        return Evaluation("pending_review", RULE_REVIEW_BAND, codes, ceiling)
    else:
        why = "ABOVE_REVIEW_BAND"
    return Evaluation("denied", RULE_ABOVE_CEILING, ("ABOVE_CEILING", why), ceiling)


def best_approvable_amount(
    score: int,
    current_limit: Decimal,
    *,
    base_score: int | None = None,
    declaration: Declaration | None = None,
    policy: CreditPolicy = CREDIT_POLICY,
) -> Decimal | None:
    """O maior valor que seria aprovado na hora, ou `None` se nenhum passa do limite atual.

    É a contraproposta de uma recusa. Os três candidatos são os únicos pontos em que a decisão
    muda abaixo do teto, e cada um é conferido pela própria política antes de ser oferecido.
    """
    ceiling = policy.ceiling_for(score)
    candidates = {ceiling, min(ceiling, policy.ceiling_for(score if base_score is None else base_score))}
    if declaration is not None:
        by_income = declaration.profile.renda_mensal * policy.max_limit_per_income
        candidates.add(min(ceiling, by_income))
    for amount in sorted(candidates, reverse=True):
        evaluation = evaluate_increase(
            score,
            current_limit,
            amount,
            base_score=base_score,
            declaration=declaration,
            policy=policy,
        )
        if evaluation.outcome == "approved":
            return amount
    return None


def _declared_data_concerns(
    score: int,
    base_score: int | None,
    requested: Decimal,
    declaration: Declaration | None,
    policy: CreditPolicy,
) -> tuple[str, ...]:
    """Motivos para uma pessoa conferir um aumento que caberia no teto.

    Só quando o aumento depende da declaração. O que o histórico já sustentava antes da
    entrevista continua aprovado na hora: responder não pode piorar o que o cliente já tinha.
    """
    if declaration is None or requested <= policy.ceiling_for(
        score if base_score is None else base_score
    ):
        return ()
    concerns = list(declaration.flags)
    if requested > declaration.profile.renda_mensal * policy.max_limit_per_income:
        concerns.append("LIMIT_ABOVE_INCOME_MULTIPLE")
    return tuple(concerns)


def evaluate_decrease(
    score: int,
    current_limit: Decimal,
    requested: Decimal,
    *,
    policy: CreditPolicy = CREDIT_POLICY,
) -> Evaluation:
    """Reduzir o próprio limite é direito do cliente: não passa por score nem por análise."""
    ceiling = policy.ceiling_for(score)
    if requested >= current_limit:
        return Evaluation("already_covered", RULE_ALREADY_COVERED, ("NOTHING_TO_LOWER",), ceiling)
    return Evaluation("approved", RULE_DECREASE, ("CUSTOMER_LOWERED_LIMIT",), ceiling)
