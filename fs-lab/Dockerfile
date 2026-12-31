FROM python@sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get -o Acquire::Retries=3 update && apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
  build-essential python3-dev clang-19 lld-19 scons pkg-config git cpio \
  ca-certificates bc bison flex libssl-dev libelf-dev zlib1g-dev m4 patch xz-utils musl-tools && \
  ln -sf /usr/bin/ld.lld-19 /usr/local/bin/ld.lld && rm -rf /var/lib/apt/lists/*
WORKDIR /lab
