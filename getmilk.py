import math
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request

app = Flask(__name__)

tasks = []          # хранилище задач (в памяти процесса)
next_id = 1         # монотонный счётчик id
_last_ts = None     # последнее выданное время created_at (для строгой монотонности)


# ---------- вспомогательные функции ----------

def now_iso():
    """Текущее время в ISO 8601 UTC; гарантирует строго возрастающие метки."""
    global _last_ts
    t = datetime.now(timezone.utc)
    if _last_ts is not None and t <= _last_ts:
        t = _last_ts + timedelta(microseconds=1)
    _last_ts = t
    return t.isoformat()


def normalize(title):
    """Схлопывает пробельные последовательности в один пробел и понижает регистр."""
    return " ".join(title.split()).lower()


def err(message, code):
    """Единый формат ошибки: {"error": "текст"}."""
    return jsonify({"error": message}), code


def find_task(task_id):
    for t in tasks:
        if t["id"] == task_id:
            return t
    return None


def title_exists(title, exclude_id=None):
    """Есть ли другая задача с таким же названием (без учёта регистра и пробелов)."""
    norm = normalize(title)
    return any(
        t["id"] != exclude_id and normalize(t["title"]) == norm for t in tasks
    )


def validate_title(data, exclude_id=None):
    """Общая валидация title: (title, None) при успехе, (None, response) при ошибке."""
    if "title" not in data:
        return None, err("поле 'title' обязательно", 400)
    title = data["title"]
    if not isinstance(title, str) or not title.strip():
        return None, err("поле 'title' должно быть непустой строкой", 422)
    title = title.strip()
    if len(title) > 200:
        return None, err("поле 'title' не должно быть длиннее 200 символов", 422)
    if title_exists(title, exclude_id):
        return None, err("задача с таким названием уже существует", 409)
    return title, None


def seed():
    """Заполняет хранилище демонстрационными задачами."""
    global tasks, next_id, _last_ts
    now = datetime.now(timezone.utc)
    demo = [
        ("Купить молоко", True, 5),
        ("Выучить REST", False, 4),
        ("Сдать лабораторную", True, 3),
        ("Проверить почту", False, 2),
        ("Позвонить маме", False, 1),
    ]
    tasks = [
        {
            "id": i,
            "title": title,
            "done": done,
            "created_at": (now - timedelta(hours=hours_ago)).isoformat(),
        }
        for i, (title, done, hours_ago) in enumerate(demo, start=1)
    ]
    next_id = len(tasks) + 1
    _last_ts = now  # новые задачи всегда позже seed-задач


# ---------- GET / — описание сервиса ----------

@app.get("/")
def index():
    return jsonify(
        {
            "service": "tasks-api",
            "seed": len(tasks),
            "endpoints": [
                "GET / — описание сервиса",
                "GET /tasks — список задач (done, q, sort, order, page, per_page)",
                "GET /tasks/<id> — одна задача",
                "POST /tasks — создание задачи",
                "PUT /tasks/<id> — полная замена задачи",
                "PATCH /tasks/<id> — частичное обновление задачи",
                "DELETE /tasks/<id> — удаление задачи",
            ],
        }
    ), 200


# ---------- GET /tasks — список с фильтрами и пагинацией ----------

def parse_int(name, default, lo, hi=None):
    """Читает целочисленный query-параметр; None — если невалиден."""
    raw = request.args.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    if value < lo or (hi is not None and value > hi):
        return None
    return value


@app.get("/tasks")
def list_tasks():
    # --- done ---
    done_raw = request.args.get("done")
    if done_raw is not None and done_raw not in ("true", "false"):
        return err("параметр 'done' должен быть 'true' или 'false'", 400)
    done = None if done_raw is None else (done_raw == "true")

    # --- q (регистронезависимый поиск с нормализацией) ---
    q = request.args.get("q")
    q_norm = normalize(q) if q else None

    # --- sort / order ---
    sort = request.args.get("sort", "created_at")
    if sort not in ("id", "title", "created_at"):
        return err("параметр 'sort' должен быть id, title или created_at", 400)
    order = request.args.get("order", "asc")
    if order not in ("asc", "desc"):
        return err("параметр 'order' должен быть 'asc' или 'desc'", 400)

    # --- page / per_page ---
    page = parse_int("page", 1, lo=1)
    if page is None:
        return err("параметр 'page' должен быть целым числом не меньше 1", 400)
    per_page = parse_int("per_page", 10, lo=1, hi=100)
    if per_page is None:
        return err("параметр 'per_page' должен быть целым числом от 1 до 100", 400)

    # --- фильтрация ---
    items = tasks
    if done is not None:
        items = [t for t in items if t["done"] == done]
    if q_norm:
        items = [t for t in items if q_norm in normalize(t["title"])]

    # --- сортировка ---
    key_funcs = {
        "id": lambda t: t["id"],
        "title": lambda t: normalize(t["title"]),
        "created_at": lambda t: t["created_at"],  # ISO 8601 сортируется как строка
    }
    items = sorted(items, key=key_funcs[sort], reverse=(order == "desc"))

    # --- пагинация ---
    total = len(items)
    pages = max(1, math.ceil(total / per_page))
    start = (page - 1) * per_page
    return jsonify(
        {
            "items": items[start:start + per_page],
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": pages,
        }
    ), 200


# ---------- GET /tasks/<id> ----------

@app.get("/tasks/<int:task_id>")
def get_task(task_id):
    task = find_task(task_id)
    if task is None:
        return err("задача не найдена", 404)
    return jsonify(task), 200


# ---------- POST /tasks — создание ----------

@app.post("/tasks")
def create_task():
    global next_id
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return err("тело запроса должно быть JSON-объектом", 400)
    title, error = validate_title(data)
    if error:
        return error
    task = {
        "id": next_id,
        "title": title,
        "done": bool(data.get("done", False)),
        "created_at": now_iso(),
    }
    tasks.append(task)
    next_id += 1
    return jsonify(task), 201


# ---------- PUT /tasks/<id> — полная замена ----------

@app.put("/tasks/<int:task_id>")
def replace_task(task_id):
    task = find_task(task_id)
    if task is None:
        return err("задача не найдена", 404)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return err("тело запроса должно быть JSON-объектом", 400)
    title, error = validate_title(data, exclude_id=task_id)
    if error:
        return error
    task["title"] = title
    task["done"] = bool(data.get("done", False))  # полное замещение: по умолчанию false
    return jsonify(task), 200


# ---------- PATCH /tasks/<id> — частичное обновление ----------

@app.patch("/tasks/<int:task_id>")
def update_task(task_id):
    task = find_task(task_id)
    if task is None:
        return err("задача не найдена", 404)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return err("тело запроса должно быть JSON-объектом", 400)
    if "title" in data:
        title, error = validate_title(data, exclude_id=task_id)
        if error:
            return error
        task["title"] = title
    if "done" in data:
        task["done"] = bool(data["done"])
    return jsonify(task), 200


# ---------- DELETE /tasks/<id> ----------

@app.delete("/tasks/<int:task_id>")
def delete_task(task_id):
    global tasks
    if find_task(task_id) is None:
        return err("задача не найдена", 404)
    tasks = [t for t in tasks if t["id"] != task_id]
    return "", 204


if __name__ == "__main__":
    seed()
    app.run(debug=True)