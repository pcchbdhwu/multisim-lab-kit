FROM python:3.12-slim
LABEL io.modelcontextprotocol.server.name="io.github.pcchbdhwu/multisim-lab-kit"
WORKDIR /app
COPY . /app
RUN pip install --no-cache-dir .
ENTRYPOINT ["multisim-lab-mcp"]
