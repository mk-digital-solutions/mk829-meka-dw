"""Lê o modelo semântico do Power BI pelo scanner (API de admin só leitura) e o entrega ao Claude-Metadata.

Roda na tauren, de hora em hora (meka-dw-powerbi.timer), com o venv ferramentas/oci-venv (oci, msal, requests).
Identidade: o service principal meka-dw-powerbi (Entra da Mekatronik), autenticado por certificado; a chave
privada fica no OCI Vault meka-dw e é lida pela instance principal da tauren, sem segredo em disco (kb/11).

Grava catalogo/_dados/powerbi_modelo.json (powerbi.normalizar). Se o hash do modelo mudou, dispara a DAG
claudemetadata_catalogo para a linhagem refletir na hora. Sem Build e sem camada visual (decisão de 24/12/2026).

    scanner.py            # varre, grava e dispara a DAG se mudou
    scanner.py --bruto X  # guarda também o scanResult cru em X (diagnóstico)
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import msal
import oci
import requests

RAIZ = Path("/data/apps/meka-dw")
sys.path.insert(0, str(RAIZ / "catalogo"))
import powerbi  # noqa: E402

TENANT = "83914608-a789-4eea-8b25-9f47552be3b7"
CLIENTE = "6c2edbf8-10e1-42cc-bb10-a9faa38a0555"
SEGREDO = "ocid1.vaultsecret.oc1.phx.amaaaaaaxumkjkqapascduf7discpxmeqgkyes55ayljfoh4prcncoahdkna"
CERT = RAIZ / "segredos/powerbi/sp.crt"
SAIDA = RAIZ / "catalogo/_dados/powerbi_modelo.json"   # catalogo-site é do uid do Airflow; aqui é do ubuntu
API = "https://api.powerbi.com/v1.0/myorg/admin/workspaces"
# Só os workspaces do app MEKATRONIK (a API de admin enxerga o tenant inteiro; o catálogo fica no que é do Meka DW).
WORKSPACES = {"1d4b7736-2c2e-448c-b20e-04d42f0393f4": "MEKATRONIK", "fdae6319-56fd-4a03-8fe6-a7ecf63b02f2": "Financeiro"}


def token() -> str:
    s = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
    b = oci.secrets.SecretsClient({"region": "us-phoenix-1"}, signer=s).get_secret_bundle(SEGREDO)
    pem = base64.b64decode(b.data.secret_bundle_content.content).decode()
    tp = subprocess.check_output(["openssl", "x509", "-in", str(CERT), "-noout", "-fingerprint", "-sha1"],
                                 text=True).split("=", 1)[1].strip().replace(":", "")
    app = msal.ConfidentialClientApplication(CLIENTE, authority=f"https://login.microsoftonline.com/{TENANT}",
                                             client_credential={"private_key": pem, "thumbprint": tp})
    r = app.acquire_token_for_client(scopes=["https://analysis.windows.net/powerbi/api/.default"])
    if "access_token" not in r:
        raise SystemExit(f"token recusado: {r.get('error')}: {r.get('error_description', '')[:200]}")
    return r["access_token"]


def vencimento_cert() -> str:
    s = subprocess.check_output(["openssl", "x509", "-in", str(CERT), "-noout", "-enddate"], text=True)
    return datetime.strptime(s.split("=", 1)[1].strip(), "%b %d %H:%M:%S %Y %Z").date().isoformat()


def varrer(h: dict) -> dict:
    ids = list(WORKSPACES)
    r = requests.post(f"{API}/getInfo", headers=h, timeout=60, json={"workspaces": ids[:100]},
                      params={"lineage": "True", "datasourceDetails": "True", "datasetSchema": "True",
                              "datasetExpressions": "True"})
    if r.status_code != 202:
        raise SystemExit(f"getInfo {r.status_code}: {r.text[:300]}")
    sid = r.json()["id"]
    for _ in range(120):
        st = requests.get(f"{API}/scanStatus/{sid}", headers=h, timeout=60).json()
        if st.get("status") == "Succeeded":
            break
        if st.get("status") == "Failed":
            raise SystemExit(f"scan falhou: {st}")
        time.sleep(5)
    else:
        raise SystemExit("scan não terminou em 10 min")
    return requests.get(f"{API}/scanResult/{sid}", headers=h, timeout=120).json()


def disparar_dag() -> None:
    subprocess.run(["docker", "exec", "airflow-airflow-scheduler-1", "airflow", "dags", "trigger",
                    "claudemetadata_catalogo"], check=False, capture_output=True, text=True, timeout=120)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bruto")
    ap.add_argument("--sem-dag", action="store_true")
    a = ap.parse_args()
    scan = varrer({"Authorization": "Bearer " + token()})
    if a.bruto:
        Path(a.bruto).write_text(json.dumps(scan, ensure_ascii=False), encoding="utf-8")
    agora = datetime.now(ZoneInfo("America/Recife")).strftime("%d/%m/%Y %H:%M")
    mod = powerbi.normalizar(scan, gerado_em=agora)
    mod["certificado_vence_em"] = vencimento_cert()
    antes = json.loads(SAIDA.read_text(encoding="utf-8")).get("hash") if SAIDA.exists() else None
    tmp = SAIDA.with_suffix(".tmp")
    tmp.write_text(json.dumps(mod, ensure_ascii=False), encoding="utf-8")
    tmp.chmod(0o644)
    tmp.replace(SAIDA)
    mudou = antes != mod["hash"]
    for d in mod["datasets"]:
        print(f"{d['workspace']} | {d['nome']} | tabelas {len(d['tabelas'])} | "
              f"medidas {sum(len(t['medidas']) for t in d['tabelas'])} | hash {d['hash'][:12]}")
    print(f"modelo {'MUDOU' if mudou else 'igual'} (hash {mod['hash'][:12]}); certificado vence em {mod['certificado_vence_em']}")
    if mudou and not a.sem_dag:
        disparar_dag()


if __name__ == "__main__":
    main()
