"""Serve the real Memory Core application on a disposable test database.

Invoked by live_memory.py under the owner's own Python. Setup follows that
owner's test fixture. Credentials are generated for this process only and
exchanged on anonymous pipes, never on the command line or in the report.
"""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile


async def serve():
    import uvicorn
    from memory_core.app import create_app
    from memory_core.config import Settings
    from memory_core.db import Database, create_all_for_tests
    from memory_core.models import ClientCredential
    from memory_core.security import hash_token

    values = json.loads(sys.stdin.readline())
    with tempfile.TemporaryDirectory(prefix="kuro-memory-test-") as path:
        directory = Path(path).resolve()
        settings = Settings(
            environment="test", _env_file=None, data_dir=directory,
            database_url=f"sqlite+pysqlite:///{(directory/'test.db').as_posix()}",
            history_grants=values["read"], experience_grants=values["capture"],
        )
        assert settings.environment == "test" and settings.database_path.parent == directory
        database = Database(settings)
        try:
            create_all_for_tests(database.engine)
            with database.session_factory() as session:
                for name, scopes in (("desktop-test", ["history:read", "experience:append"]),
                                     ("fixture-owner", ["records:write"])):
                    session.add(ClientCredential(name=name, token_hash=hash_token(values.pop(name)), scopes=scopes))
                session.commit()
            server = uvicorn.Server(uvicorn.Config(
                create_app(settings=settings, database=database), host="127.0.0.1", port=0,
                log_level="error", access_log=False,
            ))
            task = asyncio.create_task(server.serve())
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Owner failed to start")
                await asyncio.sleep(.025)
            print(server.servers[0].sockets[0].getsockname()[1], flush=True)
            await asyncio.to_thread(sys.stdin.readline)
            server.should_exit = True
            await task
        finally:
            database.dispose()


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.stdin.isatty() or not os.environ.get("KURO_TEST_OWNER"):
        raise SystemExit("Launch from live_memory.py")
    sys.path.insert(0, str(Path(sys.argv[1]).resolve(strict=True) / "src"))
    asyncio.run(serve())
