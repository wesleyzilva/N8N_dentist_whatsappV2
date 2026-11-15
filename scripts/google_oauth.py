"""Obtém o GOOGLE_REFRESH_TOKEN (OAuth de app Desktop) e lista os calendários da conta.

Pré-requisito no Google Cloud Console:
  1. Ativar a Google Calendar API.
  2. Tela de consentimento OAuth (interno ou externo, com seu e-mail como testador).
  3. Credenciais → OAuth client ID → tipo "App para computador" (Desktop).
  4. Copiar GOOGLE_CLIENT_ID e GOOGLE_CLIENT_SECRET para o .env.

Uso:
  python -m scripts.google_oauth            # abre o navegador e imprime o refresh token
  python -m scripts.google_oauth --listar   # lista os calendários (para preencher GOOGLE_CALENDAR_<UNIDADE>)

O token dá só leitura (calendar.readonly). Cole-o no .env; nunca no git.
"""

import argparse
import http.server
import json
import os
import secrets
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
ROOT = Path(__file__).resolve().parents[1]


def load_env() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def _post(url: str, data: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())


def get_refresh_token(client_id: str, client_secret: str) -> str:
    state = secrets.token_urlsafe(16)
    result: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            if q.get("state") == state and "code" in q:
                result["code"] = q["code"]
                msg = "Autorizado. Pode fechar esta aba e voltar ao terminal."
            else:
                result["error"] = q.get("error", "state inválido")
                msg = f"Falhou: {result['error']}"
            body = msg.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode(
        {"client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
         "access_type": "offline", "prompt": "consent", "state": state}
    )
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    print("Abrindo o navegador para autorizar. Se não abrir, copie esta URL:\n" + url)
    webbrowser.open(url)
    thread.join(timeout=300)
    server.server_close()
    if "code" not in result:
        sys.exit(f"Autorização não concluída: {result.get('error', 'tempo esgotado')}")
    tokens = _post(TOKEN_URL, {"code": result["code"], "client_id": client_id, "client_secret": client_secret,
                               "redirect_uri": redirect, "grant_type": "authorization_code"})
    if "refresh_token" not in tokens:
        sys.exit("O Google não devolveu refresh_token. Revogue o acesso em myaccount.google.com/permissions e rode de novo.")
    return tokens["refresh_token"]


def list_calendars(client_id: str, client_secret: str, refresh_token: str) -> None:
    token = _post(TOKEN_URL, {"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token, "grant_type": "refresh_token"})["access_token"]
    req = urllib.request.Request("https://www.googleapis.com/calendar/v3/users/me/calendarList", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        items = json.loads(resp.read().decode()).get("items", [])
    print(f"{len(items)} calendário(s):")
    for cal in items:
        print(f"  {cal.get('summary', '?'):40}  {cal['id']}")
    print("\nCopie o id de cada unidade para GOOGLE_CALENDAR_PATO_BRANCO e GOOGLE_CALENDAR_SAO_CARLOS no .env.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--listar", action="store_true", help="lista os calendários usando o GOOGLE_REFRESH_TOKEN do .env")
    args = ap.parse_args(argv)
    load_env()
    cid, secret = os.getenv("GOOGLE_CLIENT_ID", ""), os.getenv("GOOGLE_CLIENT_SECRET", "")
    if not cid or not secret or "your-google" in cid:
        sys.exit("Preencha GOOGLE_CLIENT_ID e GOOGLE_CLIENT_SECRET no .env (OAuth client do tipo Desktop).")
    if args.listar:
        list_calendars(cid, secret, os.getenv("GOOGLE_REFRESH_TOKEN", "") or sys.exit("Falta GOOGLE_REFRESH_TOKEN no .env."))
        return
    token = get_refresh_token(cid, secret)
    print("\nCole no .env (não commite):\nGOOGLE_REFRESH_TOKEN=" + token)
    print("CALENDAR_MODE=google")


if __name__ == "__main__":
    main()
