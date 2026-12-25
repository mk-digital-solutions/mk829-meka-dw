"""Configuração do servidor MCP do Meka DW. Tudo vem do ambiente (segredos/mcp.env na tauren).

Falha fechada (diretriz 24 de desenvolvimento seguro): sem MCP_SECRET ou MCP_BORDA_SEGREDO o processo não sobe.
"""
from __future__ import annotations

import os


def _obrigatorio(nome: str, minimo: int = 32) -> str:
    v = os.environ.get(nome, "").strip()
    if len(v) < minimo:
        raise SystemExit(f"{nome} ausente ou curto demais (mínimo {minimo} caracteres): o MCP não sobe sem ele")
    return v


TESTE = os.environ.get("MCP_TESTE") == "1"  # só os testes automatizados ligam (banco e segredos de teste)

ISSUER = os.environ.get("MCP_ISSUER", "https://dw.mekatronik.com.br").rstrip("/")
MCP_PATH = "/mcp"
MCP_RESOURCE = ISSUER + MCP_PATH
OAUTH_SCOPE = "dw"  # um escopo por sistema, como o Kaizen ("kaizen") e o Sandbox ("sandbox"); o papel vem do DW

SECRET = _obrigatorio("MCP_SECRET")              # HMAC do CSRF do consentimento e da confirmação
BORDA_SEGREDO = _obrigatorio("MCP_BORDA_SEGREDO")  # o nginx manda; prova que o e-mail veio da borda

# Só o callback do Meka Gateway pode registrar-se (igualdade exata de texto, decisão 007 do Kaizen)
OAUTH_CLIENT_REDIRECT_URIS = {
    u.strip() for u in os.environ.get(
        "OAUTH_CLIENT_REDIRECT_URIS", "https://mekagateway-sandbox.mxapps.io/auth/upstream/callback").split(",")
    if u.strip()
}
DOMINIOS = {"mekatronik.com.br", "mekaverso.com"}
GATEWAY_CONEXOES = "https://mekagateway-sandbox.mxapps.io/p/conexoes"

AUTH_CODE_TTL_S = 300
ACCESS_TOKEN_TTL_S = 3600
REFRESH_TOKEN_TTL_S = 90 * 24 * 3600
CSRF_TTL_S = 600

# Bancos: o DW como admin (governança, OAuth, auditoria) e como dw_leitura (banco_consultar_sql)
DW_DSN = os.environ.get("DW_PG_DSN", "")
DW_LEITURA_DSN = os.environ.get("DW_LEITURA_DSN", "")
AIRFLOW_META_DSN = os.environ.get("AIRFLOW__DATABASE__SQL_ALCHEMY_CONN", "").replace("postgresql+psycopg2://", "postgresql://")

# Airflow: API REST v2 com o token da conta local de serviço; a pessoa fica na auditoria e na nota da execução
AIRFLOW_URL = os.environ.get("MCP_AIRFLOW_URL", "http://airflow-apiserver:8080/airflow").rstrip("/")
AIRFLOW_USER = os.environ.get("AIRFLOW_ADMIN_USER", "")
AIRFLOW_PASSWORD = os.environ.get("AIRFLOW_ADMIN_PASSWORD", "")

# Arquivos que o MCP lê ou gera
EMAILS_AUTORIZADOS = os.environ.get("MCP_EMAILS_AUTORIZADOS", "/srv/acesso/emails-autorizados")
CATALOGO_JSON = os.environ.get("MCP_CATALOGO_JSON", "/srv/catalogo/catalogo.json")
LINHAGEM_JSON = os.environ.get("MCP_LINHAGEM_JSON", "/srv/catalogo/linhagem.json")
CATALOGO_CODIGO = os.environ.get("MCP_CATALOGO_CODIGO", "/opt/airflow/catalogo")  # linhagem.py (consulta)
PAINEL_JSON = os.environ.get("MCP_PAINEL_JSON", "/srv/painel/status.json")
SEMENTE_EMAILS = os.environ.get("MCP_SEMENTE_EMAILS", "/opt/mcp/semente-emails")  # bootstrap, só com a tabela vazia

RECONCILIAR_S = int(os.environ.get("MCP_RECONCILIAR_S", "300"))
