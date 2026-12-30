"""Uma instância de cada serviço e agente para todo o processo.

O chat e os endpoints diretos compartilham o cache do modelo, o cliente HTTP de câmbio e os
contadores. Fica fora dos routers para que cada um importe só daqui, e nunca um do outro.
"""

from src.agents.cambio import ExchangeAgent
from src.agents.credito import CreditAgent
from src.agents.entrevista import InterviewAgent
from src.agents.triagem import TriageAgent
from src.conversation.actions import ActionDesk
from src.conversation.dispatcher import Dispatcher
from src.conversation.engine import ConversationEngine
from src.conversation.flow import Flow
from src.conversation.flows.auth import AuthFlow
from src.conversation.flows.credit import CreditFlow
from src.conversation.flows.decisions import DecisionFlow
from src.conversation.flows.exchange import ExchangeFlow
from src.conversation.flows.interview import InterviewFlow
from src.conversation.flows.my_data import MyDataFlow
from src.conversation.flows.signup import SignupFlow
from src.conversation.flows.support import SupportFlow
from src.conversation.responses import Responder
from src.conversation.session import session_store
from src.conversation.sign_in import SignIn
from src.db.repositories import ClientRepository, DecisionRepository
from src.services.account_service import AccountService
from src.services.address_service import AddressService
from src.services.agent_access_service import AgentAccessService
from src.services.auth_service import AuthService
from src.services.cpf_provider import build_cpf_provider
from src.services.decision_service import DecisionService
from src.services.demo_service import DemoService
from src.services.insights import InsightService
from src.services.llm_service import LLMService
from src.services.review_service import ReviewService
from src.services.sandbox_service import SandboxService
from src.services.signup_service import SignupService
from src.services.support_service import SupportService

client_repository = ClientRepository()

auth_service = AuthService(client_repository=client_repository)
llm_service = LLMService()
decision_service = DecisionService()
review_service = ReviewService(client_repository)
support_service = SupportService()
account_service = AccountService(client_repository)
address_service = AddressService()
cpf_provider = build_cpf_provider()
signup_service = SignupService(
    client_repository, address_service=address_service, cpf_provider=cpf_provider
)
demo_service = DemoService(client_repository)

triage_agent = TriageAgent(client_repository, auth_service, llm_service)
credit_agent = CreditAgent(decision_service=decision_service)
interview_agent = InterviewAgent(decision_service=decision_service)
exchange_agent = ExchangeAgent()

sandbox_service = SandboxService(client_repository)
sign_in = SignIn(session_store, sandbox_service, auth_service)
action_desk = ActionDesk(decision_service)

login = AuthFlow(auth_service, client_repository, sign_in)
# Um fluxo por linha. A ordem só importa para `Flow.reads`: o primeiro que reconhece a frase a leva.
flows: list[Flow] = [
    login,
    SignupFlow(signup_service, sign_in, login),
    MyDataFlow(client_repository, DecisionRepository(), sign_in, login),
    CreditFlow(decision_service, action_desk),
    DecisionFlow(decision_service, review_service, action_desk),
    SupportFlow(support_service, decision_service, action_desk),
    InterviewFlow(action_desk, decision_service),
    ExchangeFlow(exchange_agent),
]
responder = Responder(flows, llm=llm_service, insights=InsightService(decision_service))
engine = ConversationEngine(
    store=session_store,
    dispatcher=Dispatcher(
        flows, actions=action_desk, sign_in=sign_in, llm=llm_service, responder=responder
    ),
    responder=responder,
    sign_in=sign_in,
    sandboxes=sandbox_service,
)
agent_access_service = AgentAccessService(session_store, decision_service, action_desk, responder)
