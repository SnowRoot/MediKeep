# MediKeep MCP server: exposes the MediKeep REST API as MCP tools
FROM python:3.12-slim-bookworm

# Set Python environment variables for optimization
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Create non-root user for security
RUN groupadd -r mcpuser && useradd -r -g mcpuser mcpuser

# Set work directory
WORKDIR /app

# Copy requirements first for better layer caching
COPY medikeep_mcp/requirements.txt ./requirements.txt

# Install dependencies with cache mount for faster builds
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --upgrade pip && \
    pip install -r requirements.txt

# Copy the MCP package
COPY medikeep_mcp/ ./medikeep_mcp/

# Fix line endings for all script files (Windows to Unix conversion)
RUN find /app -type f \( -name "*.py" -o -name "*.txt" \) -exec sed -i 's/\r$//' {} \; \
    && chown -R mcpuser:mcpuser /app

USER mcpuser

# Default MCP service port (container side)
ENV MCP_HOST=0.0.0.0 \
    MCP_PORT=8080

EXPOSE 8080

LABEL maintainer="afairgiant" \
    version="0.1.0" \
    description="MediKeep MCP server - exposes MediKeep medical records as LLM tools"

# Start the MCP server over streamable HTTP on /mcp
CMD ["python", "-m", "medikeep_mcp.server", "--transport", "http"]
