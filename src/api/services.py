"""Uma instância de cada serviço e agente para todo o processo.

O chat e os endpoints diretos compartilham o cache do modelo, o cliente HTTP de câmbio e os
contadores. Fica fora dos routers para que cada um importe só daqui, e nunca um do outro.
"""

from src.agents.cambio import ExchangeAgent
from src.agents.credito import CreditAgent
from src.agents.entrevista import InterviewAgent
from src.agents.orchestrator import Orchestrator
from src.agents.triagem import TriageAgent
from src.db.repositories import ClientRepository
from src.services.account_service import AccountService
from src.services.address_service import AddressService
from src.services.auth_service import AuthService
from src.services.cpf_provider import build_cpf_provider
from src.services.decision_service import DecisionService
from src.services.demo_service import DemoService
from src.services.llm_service import LLMService
from src.services.review_service import ReviewService
from src.services.signup_service import SignupService

client_repository = ClientRepository()

auth_service = AuthService(client_repository=client_repository)
llm_service = LLMService()
decision_service = DecisionService()
review_service = ReviewService(client_repository)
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
orchestrator = Orchestrator(
    credit_agent=credit_agent,
    interview_agent=interview_agent,
    exchange_agent=exchange_agent,
    client_repository=client_repository,
    auth_service=auth_service,
    llm_service=llm_service,
    signup_service=signup_service,
)
