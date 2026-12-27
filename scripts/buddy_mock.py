"""Локальный учебный собеседник с форматом HTTP Chat Completions.

Ответы выбираются из шаблонов. Внешних запросов и сохранения диалогов здесь нет.
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def reply(messages):
    system = messages[0]["content"]
    context = json.loads(system.split("\nПрофиль: ", 1)[1])
    question = messages[-1]["content"].casefold()
    budget_discussed = any(
        item["role"] == "user" and "бюджет" in item["content"].casefold()
        for item in messages[1:-1]
    )
    if "бюджет" in question or "аренд" in question:
        budget = context.get("месячная доля аренды, ₽")
        if budget:
            low, high = (f"{value:,}".replace(",", " ") for value in budget)
            advice = f"В анкете твоя доля аренды — от {low} до {high} ₽. Уточни, что входит в цену."
        else:
            advice = "Сначала запиши свою месячную долю аренды."
        advice += " Отдельно учти коммунальные расходы, транспорт и залог."
    elif "сосед" in question:
        advice = "Обсудите три вещи до заселения. Когда нужна тишина, как часто убирать и как предупреждать о гостях?"
    elif "общежити" in question:
        dorm = context.get("общежитие")
        place = f" для «{dorm}»" if dorm else ""
        advice = (f"Проверь список разрешённых вещей{place} у вуза. "
                  "На первые дни возьми полотенце, сменную обувь и свою кружку. "
                  "Покупку общей посуды лучше согласовать с соседями.")
    else:
        district = context.get("район")
        route = f" в район {district}" if district else ""
        advice = (f"Уточни время заселения и продумай дорогу{route}. "
                  "Сложи документы, зарядку и вещи на первую ночь в отдельную сумку.")
    if budget_discussed and "сосед" in question:
        advice += " Раз мы уже обсуждали бюджет, уточните ещё, как делить коммунальные платежи."
    return advice


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # Не записываем в журнал содержимое запросов и заголовки.
        pass

    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send_json(200 if self.path == "/health" else 404, {})

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_json(404, {})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 262_144:
                return self.send_json(413, {})
            data = json.loads(self.rfile.read(length))
            content = reply(data["messages"])
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            return self.send_json(400, {})
        self.send_json(200, {"choices": [{"message": {"role": "assistant", "content": content}}]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8081)
    args = parser.parse_args()
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
