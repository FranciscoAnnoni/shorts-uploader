"""Instagram via n8n en skynet (proyecto ~/Proyectos/ig-scheduler).

Copia el video a la cola de skynet y le pide a n8n que lo programe. n8n crea
el container una hora antes y lo publica a la hora: la API de Instagram no
programa Reels. Despues de publicado, n8n borra el video de skynet.
"""
import re
import socket
import subprocess
import unicodedata
from datetime import datetime
from pathlib import Path

import requests

from config import (IG_RED, IG_LAN_IP, IG_QUEUE_SSH_HOST, IG_QUEUE_DIR, IG_WEBHOOK_URL, IG_UPLOADER_KEY_FILE,
                    IG_TAILSCALE_USERSPACE_SOCK, IG_TAILSCALE_PROXY)

# Por la LAN se usa la misma clave y host key que "skynet" en ~/.ssh/config
SSH_OPTS = ["-o", "HostKeyAlias=skynet", "-i", str(Path.home() / ".ssh" / "id_ed25519"),
            "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15"] if IG_RED == "lan" else []


def _remote_name(video_path: Path, schedule_dt: datetime) -> str:
    # n8n solo acepta letras, numeros, . _ - (se usa en comandos de borrado)
    stem = unicodedata.normalize("NFKD", video_path.stem).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^A-Za-z0-9]+", "-", stem).strip("-").lower()[:60] or "video"
    return f"{schedule_dt:%Y%m%d-%H%M}-{slug}{video_path.suffix.lower()}"


async def upload(video_path: str, caption: str, schedule_dt: datetime) -> str:
    video = Path(video_path)
    name = _remote_name(video, schedule_dt)

    ssh_host, webhook_url = IG_QUEUE_SSH_HOST, IG_WEBHOOK_URL
    if IG_RED == "lan":
        # Solo IPv4: n8n no escucha por IPv6 y por ahi el webhook espera 15 s antes de reintentar
        ip = socket.gethostbyname(IG_LAN_IP)
        ssh_host, webhook_url = f"franc@{ip}", IG_WEBHOOK_URL.replace(IG_LAN_IP, ip, 1)

    print(f"[IG] Copiando a {ssh_host}:{IG_QUEUE_DIR}/{name}...")
    subprocess.run(["scp", "-q", *SSH_OPTS, str(video), f"{ssh_host}:{IG_QUEUE_DIR}/{name}"],
                   check=True, timeout=1800)

    print("[IG] Programando en n8n...")
    proxies = ({"http": IG_TAILSCALE_PROXY}
               if IG_RED == "tailscale" and IG_TAILSCALE_USERSPACE_SOCK.is_socket() else None)
    resp = requests.post(
        webhook_url,
        json={"archivo": name, "caption": caption, "publicar_en": schedule_dt.isoformat()},
        headers={"X-Uploader-Key": IG_UPLOADER_KEY_FILE.read_text().strip()},
        timeout=60,
        proxies=proxies,
    )
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if not resp.ok or not data.get("ok"):
        raise RuntimeError(f"n8n: {data.get('error') or f'HTTP {resp.status_code} {resp.text[:200]}'}")
    return f"programado #{data['id']} para {data['publicar_en']}"
