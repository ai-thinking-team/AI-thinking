FROM ubuntu:24.04

RUN apt-get update \
    && apt-get install --yes --no-install-recommends g++ nodejs openjdk-21-jdk-headless python3 time \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --no-create-home runner

COPY harness.py /runner/harness.py

USER runner
WORKDIR /tmp
ENTRYPOINT ["python3", "-I", "/runner/harness.py"]
