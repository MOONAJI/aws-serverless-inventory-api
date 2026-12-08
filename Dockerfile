# Inventory API container for ECS Fargate (served behind an Application Load Balancer).
# Base image from the ECR Public mirror of Docker Official Images (avoids Docker Hub pull limits).
FROM public.ecr.aws/docker/library/python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ app/

# Run as an unprivileged user.
RUN useradd --system --uid 10001 appuser
USER appuser

EXPOSE 8080
CMD ["python", "-m", "app.server"]
