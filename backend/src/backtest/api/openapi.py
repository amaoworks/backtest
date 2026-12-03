import json

from backtest.api.main import app

if __name__ == "__main__":
    print(json.dumps(app.openapi(), ensure_ascii=False))
