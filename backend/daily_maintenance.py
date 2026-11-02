import asyncio
import fcntl
import logging
from pathlib import Path
from routes_admin import ad_maintenance
from core import db

LOCK = "/tmp/markimagemradio-maintenance.lock"
LOG = "/opt/markimagemradio-novo/logs/maintenance.log"

async def main():
    Path(LOG).parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG,
        level=logging.INFO,
        force=True,
        format="%(asctime)s %(levelname)s %(message)s"
    )

    with open(LOCK, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logging.warning("Manutenção ignorada: outra execução está ativa")
            return

        try:
            await db.command("ping")
            result = await ad_maintenance()
            logging.info("Manutenção concluída: %s", result)
            print(result)
        except Exception:
            logging.exception("Falha na manutenção")
            raise
        finally:
            client = getattr(db, "client", None)
            if client:
                client.close()

if __name__ == "__main__":
    asyncio.run(main())
