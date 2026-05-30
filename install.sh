#!/bin/bash
set -e

echo "============================================"
echo "  XAUUSD Scalping Bot - Instalador"
echo "============================================"
echo ""

# ---- Detect OS ----
OS="$(uname -s)"
case "$OS" in
  Linux*)  PLATFORM="Linux" ;;
  Darwin*) PLATFORM="macOS" ;;
  *)       PLATFORM="Desconocido ($OS)" ;;
esac
echo "[1/7] Sistema operativo detectado: $PLATFORM"

# ---- Verify Python 3.8+ ----
echo "[2/7] Verificando Python..."
if ! command -v python3 &>/dev/null; then
  echo "ERROR: python3 no encontrado. Instala Python 3.8 o superior."
  exit 1
fi

PY_VER=$(python3 -c "import sys; print('%d%d' % (sys.version_info.major, sys.version_info.minor))")
if [ "$PY_VER" -lt "38" ]; then
  echo "ERROR: Se requiere Python 3.8+. Version actual: $(python3 --version)"
  exit 1
fi
echo "       Python encontrado: $(python3 --version)"

# ---- Create virtualenv ----
echo "[3/7] Creando entorno virtual en ./venv ..."
if [ ! -d "venv" ]; then
  python3 -m venv venv
  echo "       Entorno virtual creado."
else
  echo "       Entorno virtual ya existe, omitiendo creacion."
fi

# Activate
# shellcheck disable=SC1091
source venv/bin/activate

# ---- Install requirements ----
echo "[4/7] Instalando dependencias desde requirements.txt ..."
pip install --upgrade pip --quiet
pip install -r requirements.txt --quiet
echo "       Dependencias instaladas."

# ---- Create .env from .env.example ----
echo "[5/7] Configurando archivo .env ..."
if [ ! -f ".env" ]; then
  if [ -f ".env.example" ]; then
    cp .env.example .env
    echo "       .env creado desde .env.example. Edita las credenciales antes de usar."
  else
    cat > .env <<'ENVEOF'
# XAUUSD Scalping Bot - Configuracion
BROKER=oanda
TRADING_MODE=paper
LOG_LEVEL=INFO

# OANDA
OANDA_ACCOUNT_ID=your_account_id_here
OANDA_ACCESS_TOKEN=your_access_token_here
OANDA_ENVIRONMENT=practice

# MetaTrader 5 (opcional)
MT5_LOGIN=0
MT5_PASSWORD=
MT5_SERVER=
MT5_TERMINAL_PATH=

# Risk Management
RISK_PER_TRADE=0.015
MAX_DAILY_LOSS=0.04
MAX_TRADES_PER_DAY=6
ENVEOF
    echo "       .env creado con valores por defecto. Edita las credenciales antes de usar."
  fi
else
  echo "       .env ya existe, omitiendo creacion."
fi

# ---- Create logs/ directory ----
echo "[6/7] Creando directorio logs/ ..."
mkdir -p logs
echo "       logs/ listo."

# ---- Create launch scripts ----
echo "[7/7] Creando scripts de lanzamiento ..."

# Make main.py executable
chmod +x main.py 2>/dev/null || true

# run_web.sh
cat > run_web.sh <<'WEBEOF'
#!/bin/bash
# Inicia el bot con dashboard web en http://localhost:8000
source venv/bin/activate 2>/dev/null || true
python main.py --web --mode paper "$@"
WEBEOF

# run_terminal.sh
cat > run_terminal.sh <<'TERMEOF'
#!/bin/bash
# Inicia el bot con dashboard de terminal (rich)
source venv/bin/activate 2>/dev/null || true
python main.py --dashboard --mode paper "$@"
TERMEOF

# run_backtest.sh
cat > run_backtest.sh <<'BTEOF'
#!/bin/bash
# Ejecuta el backtester
source venv/bin/activate 2>/dev/null || true
python backtest.py "$@"
BTEOF

chmod +x run_web.sh run_terminal.sh run_backtest.sh

echo "       Scripts de lanzamiento creados."
echo ""
echo "============================================"
echo "  Instalacion completada exitosamente!"
echo "============================================"
echo ""
echo "Uso:"
echo "  ./run_web.sh               -> Bot + Dashboard web  (http://localhost:8000)"
echo "  ./run_terminal.sh          -> Bot + Dashboard terminal"
echo "  ./run_backtest.sh          -> Backtester"
echo ""
echo "Opciones adicionales:"
echo "  --mode live                -> Modo trading real (CUIDADO)"
echo "  --broker mt5               -> Usar MT5 en lugar de OANDA"
echo "  --port 9000                -> Puerto alternativo para el web dashboard"
echo ""
echo "IMPORTANTE: Edita el archivo .env con tus credenciales antes de usar."
echo ""
