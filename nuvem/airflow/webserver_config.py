"""Login do Airflow pelo Google da borda (login único com o dw.mekatronik.com.br).

A borda (oauth2-proxy + nginx) já autenticou a pessoa no Google e conferiu a lista de
/data/apps/meka-dw/acesso/emails-autorizados, gerada pelo MCP do DW a partir de governanca.papeis. O nginx repassa o e-mail no cabeçalho X-Auth-Request-Email, sempre
sobrescrito por ele (o que vier do navegador é descartado), e o Airflow confia nesse cabeçalho:
AUTH_REMOTE_USER do FAB. O apiserver não tem porta publicada; só a borda fala com ele.

A view padrão do FAB não grava o cookie de JWT que a UI do Airflow 3 exige, por isso a view abaixo
usa o redirect do provider FAB do Airflow, que gera o token. Usuário novo é criado no primeiro
acesso. O papel vem de governanca.papeis no DW, a fonte de verdade do acesso ao Meka DW desde 24/12/2026
(o MCP do DW concede e revoga pelo Meka Gateway): admin e elevado entram como Admin, gestao e leitor como
Viewer, e quem não tem papel não entra. A cada login o papel do Airflow é acertado com a tabela; o MCP também
acerta na hora em que o papel muda. Se o DW não responder, o usuário que já existe entra com o papel que tem e
o novo entra como Viewer. O usuário local "admin" continua existindo para a CLI, para o MCP e para emergência.
"""
from __future__ import annotations

import logging
import os

from flask import g, request
from flask_appbuilder import expose
from flask_appbuilder.security.manager import AUTH_REMOTE_USER
from flask_appbuilder.security.views import AuthRemoteUserView
from flask_login import login_user

from airflow.providers.fab.auth_manager.security_manager.override import FabAirflowSecurityManagerOverride
from airflow.providers.fab.www.views import redirect as redirect_com_token

log = logging.getLogger(__name__)

WTF_CSRF_ENABLED = True
AUTH_TYPE = AUTH_REMOTE_USER
AUTH_REMOTE_USER_ENV_VAR = "HTTP_X_AUTH_REQUEST_EMAIL"
AUTH_USER_REGISTRATION = True
AUTH_USER_REGISTRATION_ROLE = "Viewer"

PAPEL_AIRFLOW = {"admin": "Admin", "elevado": "Admin", "gestao": "Viewer", "leitor": "Viewer"}


def papel_no_dw(email: str) -> str | None:
    """'admin' | 'elevado' | 'gestao' | 'leitor', None sem papel, 'erro' se o DW não respondeu."""
    try:
        import psycopg

        with psycopg.connect(os.environ["DW_PG_DSN"], connect_timeout=5) as c:
            r = c.execute("select papel from governanca.papeis where email = %s", (email,)).fetchone()
        return r[0] if r else None
    except Exception:
        log.exception("login pela borda: governanca.papeis indisponível")
        return "erro"


class LoginPelaBorda(AuthRemoteUserView):
    @expose("/login/")
    def login(self):
        proximo = request.args.get("next", "") or self.appbuilder.get_url_for_index
        email = (request.environ.get(AUTH_REMOTE_USER_ENV_VAR) or "").strip().lower()
        if g.user is not None and g.user.is_authenticated:
            return redirect_com_token(proximo)
        if not email.endswith("@mekatronik.com.br"):
            log.warning("login pela borda sem e-mail válido")
            return "Acesso pelo login Google de dw.mekatronik.com.br.", 401
        sm = self.appbuilder.sm
        papel_dw = papel_no_dw(email)
        if papel_dw is None:
            return "Sem papel no Meka DW: peça acesso a um admin do DW.", 403
        user = sm.find_user(username=email)
        alvo = PAPEL_AIRFLOW.get(papel_dw)
        if user is None:
            nome = email.split("@")[0].replace(".", " ").title().split()
            user = sm.add_user(
                username=email, first_name=nome[0], last_name=" ".join(nome[1:]) or "-",
                email=email, role=sm.find_role(alvo or AUTH_USER_REGISTRATION_ROLE),
            )
        elif alvo and ([r.name for r in user.roles] != [alvo] or not user.active):
            user.roles = [sm.find_role(alvo)]
            user.active = True
            sm.update_user(user)
        if not user or not user.is_active:
            return "Usuário desativado no Airflow.", 403
        login_user(user, remember=False)
        sm.update_user_auth_stat(user)
        g.user = user
        return redirect_com_token(proximo)


class SegurancaMekaDW(FabAirflowSecurityManagerOverride):
    authremoteuserview = LoginPelaBorda


SECURITY_MANAGER_CLASS = SegurancaMekaDW
