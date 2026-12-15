# Optional PowerShell settings. Run in the same shell as Start-Fiscal.ps1.
# Set the read token without putting it in command history (PowerShell 7).
$env:FISCAL_READ_TOKEN = Read-Host 'B read token' -MaskInput
# $env:FISCAL_DB_PATH = 'path/to/local/reviewed.sqlite'
# $env:UV_CACHE_DIR = 'path/to/local/uv-cache'
# Optional real-model validation
# $env:FISCAL_SOURCE_DIR = 'path/to/team-authorized/source-fixtures'
# $env:DEER_FLOW_CONFIG_PATH = 'path/to/backend/deploy/fiscal/model.example.yaml'
# $env:FISCAL_MODEL_ID = 'provider-model-id'
# $env:FISCAL_MODEL_BASE_URL = 'https://authorized-provider.example/v1'
# $env:FISCAL_MODEL_API_KEY = Read-Host 'Model API key' -MaskInput
