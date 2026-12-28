"""The credentials of the tests and the values of the fake credential store. The system names are invented.

The user name and the password are the login of the verified fake of the Agent Broker.
"""
from gustav_agent_broker_client.testing import PASSWORD, USERNAME
from maya_creds import FakeSecret

import postgres_server

from gustav_voice_code_voice_client.credentials import Credentials, SecretRef

VAULT = "vault-example"
CREDENTIALS = Credentials(
    vault=VAULT, socket="",
    broker_username=SecretRef(system="Example Broker 01", key="username", env="GUSTAV_VOICE_CODE_BROKER_USERNAME"),
    broker_password=SecretRef(system="Example Broker 01", key="password", env="GUSTAV_VOICE_CODE_BROKER_PASSWORD"),
    database_password=SecretRef(system="Example Database 01", key="password", env="GUSTAV_VOICE_CODE_DATABASE_PASSWORD"),
    admin_password=SecretRef(system="Example Admin 01", key="password", env="GUSTAV_VOICE_CODE_ADMIN_PASSWORD"),
    hf_token=SecretRef(system="Example HF 01", key="token", env="GUSTAV_VOICE_CODE_HF_TOKEN"))
DISCORD_BOT_TOKEN = SecretRef(system="Example Discord 01", key="token", env="GUSTAV_VOICE_CODE_DISCORD_BOT_TOKEN")
LIVEKIT_API_KEY = SecretRef(system="Example LiveKit 01", key="api_key", env="GUSTAV_VOICE_CODE_LIVEKIT_API_KEY")
LIVEKIT_API_SECRET = SecretRef(system="Example LiveKit 01", key="api_secret",
                               env="GUSTAV_VOICE_CODE_LIVEKIT_API_SECRET")
LIVEKIT_KEY_VALUE, LIVEKIT_SECRET_VALUE = "voice_code", "an-api-secret-of-the-tests-0123456789"
ADMIN_PASSWORD_VALUE = "admin-test-password"
# Each secret of the tests with its value in the fake store.
SECRET_VALUES: list[tuple[SecretRef, str]] = [
    (CREDENTIALS.broker_username, USERNAME), (CREDENTIALS.broker_password, PASSWORD),
    (CREDENTIALS.database_password, postgres_server.PASSWORD), (CREDENTIALS.admin_password, ADMIN_PASSWORD_VALUE),
    (CREDENTIALS.hf_token, "hf-test-token"), (DISCORD_BOT_TOKEN, "discord-test-token"),
    (LIVEKIT_API_KEY, LIVEKIT_KEY_VALUE), (LIVEKIT_API_SECRET, LIVEKIT_SECRET_VALUE)]
FAKE_SECRETS = [FakeSecret(vault=VAULT, system=ref.system, key=ref.key, value=value) for ref, value in SECRET_VALUES]
