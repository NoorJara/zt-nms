# zt-lab/cli-sim — simulated CLI devices (SSH + Telnet). LAB ONLY, never part of the product.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends iproute2 \
 && rm -rf /var/lib/apt/lists/*

# Exact, hash-verified versions exported from uv.lock (`labcli` group) by `make lab-requirements`.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt

COPY fake_device.py /usr/local/bin/zt-lab-cli
RUN chmod 0755 /usr/local/bin/zt-lab-cli
# the simulated console server (zt-lab-console) imports the same device CLI
COPY fake_device.py fake_console.py /opt/zt-lab/

# devices.conf and the synthetic outputs are mounted read-only (/etc/zt-lab, /outputs).
ENTRYPOINT ["python", "/usr/local/bin/zt-lab-cli"]
