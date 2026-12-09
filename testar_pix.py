"""Diagnóstico privado, executado no computador do comprador de teste.
Não é importado pelo backend nem chamado por visitantes.
"""
import argparse
import base64
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
SITE = "https://upsellbellamour.vercel.app"
CONFIG = ROOT / "dados_pix.local.json"
RESULT = ROOT / "resultado_pix.local.json"
QR = ROOT / "qr_pix.local.png"

def request(path, method="GET", data=None, token=None):
    headers = {"Accept": "application/json", "Origin": SITE}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Pix-Token"] = token
    req = Request(SITE + path, method=method, headers=headers,
                  data=json.dumps(data).encode("utf-8") if data is not None else None)
    try:
        with urlopen(req, timeout=40) as response:
            status, raw = response.status, response.read()
    except HTTPError as exc:
        status, raw = exc.code, exc.read()
    print("HTTP", status)
    try:
        data = json.loads(raw)
    except ValueError:
        print("Resposta não JSON. Consulte os logs da Vercel.")
        raise SystemExit(1)
    if not isinstance(data, dict):
        raise SystemExit("Formato de resposta inesperado.")
    if not 200 <= status < 300:
        print("Erro:", data.get("detail", data.get("message", "Consulte os logs.")))
        raise SystemExit(1)
    return data

def read_config():
    if not CONFIG.is_file():
        raise SystemExit("Copie dados_pix.example.json para dados_pix.local.json e preencha seus próprios dados.")
    body = json.loads(CONFIG.read_text(encoding="utf-8"))
    fields = ("name", "email", "cpf", "phone", "zipCode", "street",
              "streetNumber", "neighborhood", "city", "state")
    if not isinstance(body, dict) or not all(isinstance(body.get(k), str) and body[k].strip() for k in fields):
        raise SystemExit("Preencha todos os campos obrigatórios.")
    return {**{k: body[k] for k in fields}, "complement": body.get("complement", ""), "consent": True}

def display(result):
    print("Transação:", result.get("transactionId"))
    print("Status:", result.get("state"))
    if result.get("code"):
        print("Pix Copia e Cola:", result["code"])
    image = result.get("qrImage", "")
    if image.startswith("data:image/png;base64,"):
        QR.write_bytes(base64.b64decode(image.split(",", 1)[1], validate=True))
        print("QR Code salvo em", QR.name)
    if result.get("secureUrl"):
        print("Link da operadora:", result["secureUrl"])
    if not result.get("code") and result.get("state") != "paid":
        print("A operadora ainda não retornou um código Pix. Consulte o status.")

def main():
    parser = argparse.ArgumentParser(description="Teste privado da API real de Pix (R$ 24,90).")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--conexao", action="store_true", help="Somente consulta a API; não cria cobrança.")
    group.add_argument("--gerar", action="store_true", help="Cria uma cobrança real.")
    group.add_argument("--status", action="store_true", help="Consulta cobrança já criada.")
    args = parser.parse_args()
    if args.conexao:
        print(json.dumps(request("/api/health"), ensure_ascii=False, indent=2))
        return
    if args.status:
        if not RESULT.is_file():
            raise SystemExit("Nenhum teste registrado.")
        token = json.loads(RESULT.read_text(encoding="utf-8")).get("statusToken")
        if not token:
            raise SystemExit("Resultado anterior incerto. Consulte o painel Beehive antes de repetir.")
        display(request("/api/direct-pix", token=token))
        return
    body = read_config()
    if RESULT.exists():
        raise SystemExit("Já há uma tentativa registrada. Consulte --status ou o painel da Beehive antes de iniciar outra.")
    if input("Gerar uma cobrança REAL de R$ 24,90 usando seus dados? Digite GERAR: ") != "GERAR":
        return
    # O marcador impede repetição automática em caso de timeout.
    with RESULT.open("x", encoding="utf-8") as file:
        json.dump({"state": "pending"}, file)
    try:
        result = request("/api/direct-pix", "POST", body)
    except URLError:
        raise SystemExit("Falha de rede. Verifique o painel antes de repetir; não foi possível confirmar se a cobrança foi criada.")
    RESULT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    display(result)

if __name__ == "__main__":
    main()
