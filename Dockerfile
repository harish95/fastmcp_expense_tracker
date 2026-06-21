# Use a lightweight official Python image
FROM python:3.11-slim

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080 \
    DB_PATH=/data/expenses.db

# Create directory for database persistence
RUN mkdir -p /data

# Set working directory
WORKDIR /app

# Install uv for fast dependency installation
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Copy dependency definition files
COPY pyproject.toml uv.lock ./

# Install dependencies using uv (excluding self)
RUN uv pip install --system --no-cache -r pyproject.toml uvicorn

# Copy the rest of the application code
COPY main.py categories.json ./

# Expose port (Cloud Run sets PORT environment variable, which defaults to 8080)
EXPOSE 8080

# Command to run the application using uvicorn pointing to main:app
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT}"]
