FROM python:3.12-slim

WORKDIR /app

# arm64-friendly: everything below installs from prebuilt manylinux/aarch64
# wheels, so no compiler/rust toolchain is required.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY service.py seed_demo_model.py ./

# setuptools<81 is pinned on purpose (see requirements.txt); silence its
# known-harmless deprecation warning so real errors stand out in the logs
ENV PYTHONWARNINGS="ignore:pkg_resources is deprecated:UserWarning"

EXPOSE 8000

CMD ["bentoml", "serve", "service:ServeDemo", "--host", "0.0.0.0", "--port", "8000"]
