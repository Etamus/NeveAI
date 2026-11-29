import pytest

from neveai.utils.macro_workbooks import macro_action
from neveai.utils.sap_session_repair import ACTION


@pytest.mark.parametrize("request_text", [
    "Quero que corrija a conexão SAP da macro e me devolva corrigido",
    "Conserte a conexão da macro com o SAP.",
    "Por favor, ajuste a sessão do SAP na macro VBA anexa.",
    "Please repair the SAP GUI connection in the attached VBA macro.",
])
def test_session_repair_intent(request_text):
    assert macro_action(request_text) == ACTION


@pytest.mark.parametrize("request_text", [
    'Explique o pedido "corrija a conexão SAP da macro".',
    "Não corrija a conexão SAP da macro.",
    "Gere um PDF sobre a conexão SAP da macro.",
    "Corrija a conexão SAP da macro e execute-a.",
    "Corrija a conexão SAP da macro e troque a senha.",
])
def test_session_repair_is_not_implied(request_text):
    assert macro_action(request_text) != ACTION
