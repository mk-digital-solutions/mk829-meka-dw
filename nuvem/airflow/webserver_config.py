"""Login do Airflow pelo Google da borda (login único com o dw.mekatronik.com.br).

A borda (oauth2-proxy + nginx) já autenticou a pessoa no Google e conferiu a lista de
borda/emails-autorizados. O nginx repassa o e-mail no cabeçalho X-Auth-Request-Email, sempre
sobrescrito por ele (o que vier do navegador é descartado), e o Airflow confia nesse cabeçalho:
AUTH_REMOTE_USER do FAB. O apiserver não tem porta publicada; só a borda fala com ele.

A view padrão do FAB não grava o cookie de JWT que a UI do Airflow 3 exige, por isso a view abaixo
usa o redirect do provider FAB do Airflow, que gera o token. Usuário novo é criado no primeiro
acesso, com o papel dado por PAPEIS (ou Viewer). O usuário local "admin" continua existindo para a
CLI e para emergência.
"""
from __future__ import annotations

import logging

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

# Equipe de DataOps administra; os demais da lista da borda só leem.
ADMINS = {
    "hugo.fonseca@mekatronik.com.br",
    "wollace.dantas@mekatronik.com.br",
    "rafael.rocha@mekatronik.com.br",
    "ewerton.santos@mekatronik.com.br",
    "igor.cabral@mekatronik.com.br",
    "jose.almeida@mekatronik.com.br",
    "vitoria.lima@mekatronik.com.br",
}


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
        user = sm.find_user(username=email)
        if user is None:
            papel = "Admin" if email in ADMINS else AUTH_USER_REGISTRATION_ROLE
            nome = email.split("@")[0].replace(".", " ").title().split()
            user = sm.add_user(
                username=email, first_name=nome[0], last_name=" ".join(nome[1:]) or "-",
                email=email, role=sm.find_role(papel),
            )
        if not user or not user.is_active:
            return "Usuário desativado no Airflow.", 403
        login_user(user, remember=False)
        sm.update_user_auth_stat(user)
        g.user = user
        return redirect_com_token(proximo)


class SegurancaMekaDW(FabAirflowSecurityManagerOverride):
    authremoteuserview = LoginPelaBorda


SECURITY_MANAGER_CLASS = SegurancaMekaDW
