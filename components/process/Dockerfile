# Image of gustav_voice_code: the components process, voice_client, web, admin_console, discord_bot and livekit_bot in one
# process.
# The build context is the root of the repository: the release workflow builds from the files of the tag.
# .dockerignore keeps git data and local files out. The image holds no secret and no vault.
# maya-creds and the client library of the Agent Broker come as release wheels, pinned by URL in requirements.txt.
# A host mounts the socket folder /run/maya of the credential daemon (compose.override.yaml of the host).
# ARG BASE_IMAGE names the base image by its tag and its digest: each build uses the image of the digest.
# The labels org.opencontainers.image.base.* record it. The owner changes the digest by hand.
# Each build upgrades the apt packages from the live Ubuntu archive. For fixes of OS packages, release again.
ARG BASE_IMAGE=docker.io/library/ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd
FROM ${BASE_IMAGE}
# The release workflow sets BUILD_TIME at each build: each later step runs again, and apt upgrades the packages.
ARG BUILD_TIME=unknown
LABEL org.opencontainers.image.created=${BUILD_TIME}

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH=/opt/venv/bin:$PATH

# Python 3.14 in a venv, and Opus for Discord voice. The voice client uses no GPU.
# The archive server can fail to deliver a file: apt retries each download.
RUN printf 'Acquire::Retries "10";\nAcquire::http::Timeout "120";\nAcquire::https::Timeout "120";\n' > /etc/apt/apt.conf.d/80-retries \
    && apt-get update -q --error-on=any \
    && apt-get upgrade -y -q \
    && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates git libopus0 \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/venv

# The audio and model libraries first: this layer changes only when their pins change.
COPY components/voice_client/requirements-audio.txt /tmp/voice_client/requirements-audio.txt
COPY components/discord_bot/requirements-audio.txt /tmp/discord_bot/requirements-audio.txt
COPY components/livekit_bot/requirements-sdk.txt /tmp/livekit_bot/requirements-sdk.txt
COPY components/process/requirements-audio.txt /tmp/process/requirements-audio.txt
RUN pip install -r /tmp/process/requirements-audio.txt

COPY . /opt/gustav_voice_code
WORKDIR /opt/gustav_voice_code/components/process
# requirements.txt has the wheels of maya-creds and of the client library of the Agent Broker, and the editable
# installs of each component. The components find config/ from their source folders, so they must stay editable installs.
# pytest stays for run.sh qas: the tests on the target machine run in this image.
RUN pip install -r requirements.txt pytest==9.1.1 \
    && python ../discord_bot/src/gustav_voice_code_discord_bot/install_pycord.py --work /tmp/pycord \
    && rm -rf /tmp/pycord /tmp/voice_client /tmp/discord_bot /tmp/livekit_bot /tmp/process

# compose.yaml sets the user of the container and its HOME, a tmpfs.

# Declared here, not at the top: each RUN after an ARG depends on its value, and a new commit would rebuild each layer.
ARG GUSTAV_VOICE_CODE_COMMIT=unknown
ARG GUSTAV_VOICE_CODE_COMMIT_DATE=
ARG GUSTAV_VOICE_CODE_COMMIT_SUBJECT=
ENV GUSTAV_VOICE_CODE_COMMIT=${GUSTAV_VOICE_CODE_COMMIT}
ENV GUSTAV_VOICE_CODE_COMMIT_DATE="${GUSTAV_VOICE_CODE_COMMIT_DATE}" \
    GUSTAV_VOICE_CODE_COMMIT_SUBJECT="${GUSTAV_VOICE_CODE_COMMIT_SUBJECT}"
ENTRYPOINT ["python", "-m", "gustav_voice_code_process"]
