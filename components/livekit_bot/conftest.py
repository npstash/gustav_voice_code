"""Keep the temporary folders of pytest in the project. Give the credential store of the test process.

pytest makes --basetemp without its parent folder. .local_assets/ is gitignored, so a
new clone has no such folder. Make the parent folder before the first test.

maya-creds gives one store and one preload to each process. The fixture ``store`` makes the fake store one time
and preloads each secret of the tests, as the start of a process does.
"""
import sys
from pathlib import Path

import pytest

# The tests use the fake Agent Broker and the credentials of the tests of voice_client.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "voice_client" / "tests"))

from maya_creds import CredentialStore, CredentialStoreFactory  # noqa: E402
from secrets_rig import FAKE_SECRETS, SECRET_VALUES, VAULT  # noqa: E402

from gustav_voice_code_voice_client import credentials  # noqa: E402

BASETEMP: Path = Path(__file__).resolve().parent / ".local_assets" / "pytest"


def pytest_configure(config: pytest.Config) -> None:
    if config.option.basetemp:
        return
    BASETEMP.parent.mkdir(parents=True, exist_ok=True)
    config.option.basetemp = str(BASETEMP)


@pytest.fixture(scope="session")
def store() -> CredentialStore:
    made = CredentialStoreFactory.fake(secrets=FAKE_SECRETS)
    credentials.preload(made, VAULT, [ref for ref, _ in SECRET_VALUES])
    return made
