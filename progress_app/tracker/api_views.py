import json
from datetime import date

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import ClientSetting, Goal, GoalView, Objective, ObjectiveReaction, ObjectiveView, Reaction
from .utils import CLIENT_ID_COOKIE, get_client_id, get_reset_hour, get_today

_VALID_TAGS = {choice[0] for choice in Goal.TAG_CHOICES}
_VALID_DIFFICULTIES = {"small", "medium", "large"}
_WEIGHT_MAP = {"small": 1, "medium": 3, "large": 5}
_REACTION_EMOJI = {"fire": "🔥", "clap": "👏", "muscle": "💪"}
_WEEKDAY_JA = ["月", "火", "水", "木", "金", "土", "日"]
_VALID_LEVELS = {choice[0] for choice in Objective.LEVEL_CHOICES}


def _attach_cookie(response, client_id, is_new):
    if is_new:
        response.set_cookie(
            CLIENT_ID_COOKIE,
            client_id,
            max_age=60 * 60 * 24 * 365,
            samesite="None",
            httponly=True,
            secure=True,
        )
    return response


def _reaction_counts(obj, client_id):
    """Goal / Objective 共通。reactions（related_name）を集計する"""
    reaction_counts = {}
    for rtype, emoji in _REACTION_EMOJI.items():
        count = obj.reactions.filter(reaction_type=rtype).count()
        reacted = False
        if client_id:
            reacted = obj.reactions.filter(reaction_type=rtype, client_id=client_id).exists()
        reaction_counts[rtype] = {"emoji": emoji, "count": count, "reacted": reacted}
    return reaction_counts


def _goal_to_dict(goal, client_id=None):
    reaction_counts = _reaction_counts(goal, client_id)

    return {
        "id": goal.id,
        "title": goal.title,
        "difficulty": goal.difficulty,
        "weight": goal.weight,
        "is_done": goal.is_done,
        "tag": goal.tag,
        "date": goal.date.isoformat(),
        "created_at": goal.created_at.isoformat(),
        "view_count": goal.views.count(),
        "reaction_counts": reaction_counts,
        "is_mine": goal.client_id == client_id if client_id else None,
        "objective_id": goal.objective_id,
        "objective_title": goal.objective.title if goal.objective_id else None,
    }


def _resolve_objective(body, client_id):
    """
    body の objective_id を自分の中期・長期目標に解決する。
    戻り値: (objective または None, エラーレスポンス または None)
    """
    objective_id = body.get("objective_id")
    if objective_id is None:
        return None, None
    if type(objective_id) is not int:
        return None, JsonResponse({"error": "紐づける目標が不正です"}, status=400)
    objective = Objective.objects.filter(id=objective_id, client_id=client_id).first()
    if objective is None:
        return None, JsonResponse({"error": "紐づける目標が見つかりません"}, status=400)
    return objective, None


@csrf_exempt
@require_http_methods(["GET", "POST"])
def goals(request):
    client_id, is_new = get_client_id(request)
    today = get_today(client_id)

    if request.method == "GET":
        goal_list = Goal.objects.filter(client_id=client_id, date=today).order_by("-created_at")
        total_weight = sum(g.weight for g in goal_list)
        done_weight = sum(g.weight for g in goal_list if g.is_done)
        progress = 0 if total_weight == 0 else int(done_weight / total_weight * 100)

        data = {
            "today": today.isoformat(),
            "today_str": f"{today.year}年{today.month}月{today.day}日（{_WEEKDAY_JA[today.weekday()]}）",
            "progress_percent": progress,
            "total_weight": total_weight,
            "done_weight": done_weight,
            "goals": [_goal_to_dict(g, client_id) for g in goal_list],
        }
        response = JsonResponse(data)
        return _attach_cookie(response, client_id, is_new)

    # POST
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    title = (body.get("title") or "").strip()
    difficulty = body.get("difficulty")
    tag = body.get("tag") or "未分類"

    if not title:
        return JsonResponse({"error": "タイトルを入力してください"}, status=400)
    if difficulty not in _VALID_DIFFICULTIES:
        return JsonResponse({"error": "難易度が不正です"}, status=400)
    if tag not in _VALID_TAGS:
        tag = "未分類"
    objective, error = _resolve_objective(body, client_id)
    if error:
        return error

    goal = Goal.objects.create(
        client_id=client_id,
        title=title,
        difficulty=difficulty,
        weight=_WEIGHT_MAP[difficulty],
        is_done=False,
        date=today,
        tag=tag,
        objective=objective,
    )
    response = JsonResponse(_goal_to_dict(goal, client_id), status=201)
    return _attach_cookie(response, client_id, is_new)


@csrf_exempt
@require_http_methods(["PUT", "DELETE"])
def goal_detail(request, goal_id):
    client_id, is_new = get_client_id(request)
    try:
        goal = Goal.objects.get(id=goal_id, client_id=client_id)
    except Goal.DoesNotExist:
        return JsonResponse({"error": "Not found"}, status=404)

    if request.method == "DELETE":
        goal.delete()
        response = JsonResponse({"deleted": True})
        return _attach_cookie(response, client_id, is_new)

    # PUT
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    title = (body.get("title") or "").strip()
    difficulty = body.get("difficulty")
    tag = body.get("tag") or "未分類"

    if not title:
        return JsonResponse({"error": "タイトルを入力してください"}, status=400)
    if difficulty not in _VALID_DIFFICULTIES:
        return JsonResponse({"error": "難易度が不正です"}, status=400)
    if tag not in _VALID_TAGS:
        tag = "未分類"

    goal.title = title
    goal.difficulty = difficulty
    goal.weight = _WEIGHT_MAP[difficulty]
    goal.tag = tag
    update_fields = ["title", "difficulty", "weight", "tag"]
    # 1.1 以前のアプリは objective_id を送らないので、キーがあるときだけ更新する
    if "objective_id" in body:
        objective, error = _resolve_objective(body, client_id)
        if error:
            return error
        goal.objective = objective
        update_fields.append("objective")
    goal.save(update_fields=update_fields)

    response = JsonResponse(_goal_to_dict(goal, client_id))
    return _attach_cookie(response, client_id, is_new)


@csrf_exempt
@require_http_methods(["POST"])
def toggle_goal(request, goal_id):
    client_id, is_new = get_client_id(request)
    try:
        goal = Goal.objects.get(id=goal_id, client_id=client_id)
    except Goal.DoesNotExist:
        return JsonResponse({"error": "Not found"}, status=404)

    goal.is_done = not goal.is_done
    goal.save(update_fields=["is_done"])

    response = JsonResponse({"id": goal.id, "is_done": goal.is_done})
    return _attach_cookie(response, client_id, is_new)


@require_http_methods(["GET"])
def timeline_api(request, tag):
    client_id, is_new = get_client_id(request)
    today = get_today(client_id)

    if tag not in _VALID_TAGS:
        return JsonResponse({"error": "Invalid tag"}, status=400)

    goal_list = Goal.objects.filter(tag=tag, date=today).order_by("-created_at")

    for goal in goal_list:
        if goal.client_id != client_id:
            GoalView.objects.get_or_create(goal=goal, client_id=client_id)

    data = {
        "tag": tag,
        "today_str": f"{today.year}年{today.month}月{today.day}日（{_WEEKDAY_JA[today.weekday()]}）",
        "goals": [_goal_to_dict(g, client_id) for g in goal_list],
    }
    response = JsonResponse(data)
    return _attach_cookie(response, client_id, is_new)


@csrf_exempt
@require_http_methods(["POST"])
def react_goal_api(request, goal_id, reaction_type):
    if reaction_type not in _REACTION_EMOJI:
        return JsonResponse({"error": "invalid reaction"}, status=400)

    client_id, is_new = get_client_id(request)
    try:
        goal = Goal.objects.get(id=goal_id)
    except Goal.DoesNotExist:
        return JsonResponse({"error": "Not found"}, status=404)

    reaction, created = Reaction.objects.get_or_create(
        goal=goal, client_id=client_id, reaction_type=reaction_type
    )
    if not created:
        reaction.delete()
        reacted = False
    else:
        reacted = True

    count = goal.reactions.filter(reaction_type=reaction_type).count()
    response = JsonResponse({"reacted": reacted, "count": count})
    return _attach_cookie(response, client_id, is_new)


@require_http_methods(["GET"])
def history_api(request):
    client_id, is_new = get_client_id(request)
    today = get_today(client_id)

    past_goals = Goal.objects.filter(client_id=client_id, date__lt=today).order_by("-date", "-created_at")

    from collections import defaultdict
    days = defaultdict(list)
    for goal in past_goals:
        days[goal.date].append(goal)

    history_list = []
    for date in sorted(days.keys(), reverse=True):
        day_goals = days[date]
        total = sum(g.weight for g in day_goals)
        done = sum(g.weight for g in day_goals if g.is_done)
        progress = 0 if total == 0 else int(done / total * 100)
        history_list.append({
            "date": date.isoformat(),
            "date_str": f"{date.year}年{date.month}月{date.day}日（{_WEEKDAY_JA[date.weekday()]}）",
            "progress": progress,
            "goals": [_goal_to_dict(g, client_id) for g in day_goals],
        })

    response = JsonResponse({"history": history_list})
    return _attach_cookie(response, client_id, is_new)


@require_http_methods(["GET"])
def tag_choices_api(request):
    response = JsonResponse({"tags": [{"value": v, "label": l} for v, l in Goal.TAG_CHOICES]})
    return response


@csrf_exempt
@require_http_methods(["GET", "PUT"])
def settings_api(request):
    client_id, is_new = get_client_id(request)

    if request.method == "PUT":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        reset_hour = body.get("reset_hour")
        valid_hours = {h for h, _ in ClientSetting.RESET_HOUR_CHOICES}
        if type(reset_hour) is not int or reset_hour not in valid_hours:
            return JsonResponse({"error": "リセット時刻が不正です"}, status=400)

        ClientSetting.objects.update_or_create(client_id=client_id, defaults={"reset_hour": reset_hour})

    response = JsonResponse({"reset_hour": get_reset_hour(client_id)})
    return _attach_cookie(response, client_id, is_new)


# MARK: - 中期・長期の目標


def _objective_to_dict(objective, client_id, today):
    daily = objective.daily_goals.all()
    return {
        "id": objective.id,
        "title": objective.title,
        "level": objective.level,
        "parent_id": objective.parent_id,
        "deadline": objective.deadline.isoformat(),
        "days_left": (objective.deadline - today).days,
        "is_done": objective.is_done,
        "tag": objective.tag,
        "created_at": objective.created_at.isoformat(),
        # 紐づいた日々の目標の数（参考表示用）
        "daily_total": daily.count(),
        "daily_done": daily.filter(is_done=True).count(),
        "reaction_counts": _reaction_counts(objective, client_id),
        "view_count": objective.views.count(),
        "is_mine": objective.client_id == client_id,
    }


def _parse_objective_body(request, client_id, objective=None):
    """
    POST / PUT 共通のバリデーション。
    戻り値: (保存する値の dict, エラーレスポンス または None)
    """
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return None, JsonResponse({"error": "Invalid JSON"}, status=400)

    title = (body.get("title") or "").strip()
    level = body.get("level")
    tag = body.get("tag") or "未分類"
    parent_id = body.get("parent_id")

    if not title:
        return None, JsonResponse({"error": "タイトルを入力してください"}, status=400)
    if level not in _VALID_LEVELS:
        return None, JsonResponse({"error": "目標の種類が不正です"}, status=400)
    if tag not in _VALID_TAGS:
        tag = "未分類"
    try:
        deadline = date.fromisoformat(body.get("deadline") or "")
    except (TypeError, ValueError):
        return None, JsonResponse({"error": "期限日が不正です"}, status=400)
    if objective is None and deadline < get_today(client_id):
        return None, JsonResponse({"error": "期限日は今日以降にしてください"}, status=400)

    parent = None
    if parent_id is not None:
        if level != "mid":
            return None, JsonResponse({"error": "長期目標は他の目標に紐づけられません"}, status=400)
        if type(parent_id) is not int:
            return None, JsonResponse({"error": "紐づける長期目標が不正です"}, status=400)
        parent = Objective.objects.filter(id=parent_id, client_id=client_id, level="long").first()
        if parent is None:
            return None, JsonResponse({"error": "紐づける長期目標が見つかりません"}, status=400)
    if objective is not None and level == "mid" and objective.level == "long" and objective.children.exists():
        return None, JsonResponse({"error": "中期目標が紐づいている長期目標は中期に変更できません"}, status=400)

    return {"title": title, "level": level, "tag": tag, "deadline": deadline, "parent": parent}, None


@csrf_exempt
@require_http_methods(["GET", "POST"])
def objectives(request):
    client_id, is_new = get_client_id(request)
    today = get_today(client_id)

    if request.method == "GET":
        # 未達成 → 達成済み、それぞれ期限が近い順
        objective_list = Objective.objects.filter(client_id=client_id).order_by("is_done", "deadline", "-created_at")
        data = {
            "today": today.isoformat(),
            "objectives": [_objective_to_dict(o, client_id, today) for o in objective_list],
        }
        response = JsonResponse(data)
        return _attach_cookie(response, client_id, is_new)

    values, error = _parse_objective_body(request, client_id)
    if error:
        return error
    objective = Objective.objects.create(client_id=client_id, **values)
    response = JsonResponse(_objective_to_dict(objective, client_id, today), status=201)
    return _attach_cookie(response, client_id, is_new)


@csrf_exempt
@require_http_methods(["PUT", "DELETE"])
def objective_detail(request, objective_id):
    client_id, is_new = get_client_id(request)
    try:
        objective = Objective.objects.get(id=objective_id, client_id=client_id)
    except Objective.DoesNotExist:
        return JsonResponse({"error": "Not found"}, status=404)

    if request.method == "DELETE":
        # 紐づいた中期目標・日々の目標は消さず、紐づけだけ外れる（SET_NULL）
        objective.delete()
        response = JsonResponse({"deleted": True})
        return _attach_cookie(response, client_id, is_new)

    values, error = _parse_objective_body(request, client_id, objective)
    if error:
        return error
    if values["parent"] is not None and values["parent"].id == objective.id:
        return JsonResponse({"error": "自分自身には紐づけられません"}, status=400)
    for field, value in values.items():
        setattr(objective, field, value)
    objective.save()
    response = JsonResponse(_objective_to_dict(objective, client_id, get_today(client_id)))
    return _attach_cookie(response, client_id, is_new)


@csrf_exempt
@require_http_methods(["POST"])
def toggle_objective(request, objective_id):
    client_id, is_new = get_client_id(request)
    try:
        objective = Objective.objects.get(id=objective_id, client_id=client_id)
    except Objective.DoesNotExist:
        return JsonResponse({"error": "Not found"}, status=404)

    objective.is_done = not objective.is_done
    objective.save(update_fields=["is_done"])
    response = JsonResponse({"id": objective.id, "is_done": objective.is_done})
    return _attach_cookie(response, client_id, is_new)


@csrf_exempt
@require_http_methods(["POST"])
def react_objective_api(request, objective_id, reaction_type):
    if reaction_type not in _REACTION_EMOJI:
        return JsonResponse({"error": "invalid reaction"}, status=400)

    client_id, is_new = get_client_id(request)
    try:
        objective = Objective.objects.get(id=objective_id)
    except Objective.DoesNotExist:
        return JsonResponse({"error": "Not found"}, status=404)

    reaction, created = ObjectiveReaction.objects.get_or_create(
        objective=objective, client_id=client_id, reaction_type=reaction_type
    )
    if not created:
        reaction.delete()
    count = objective.reactions.filter(reaction_type=reaction_type).count()
    response = JsonResponse({"reacted": created, "count": count})
    return _attach_cookie(response, client_id, is_new)


@require_http_methods(["GET"])
def timeline_objectives_api(request, tag):
    """
    タグ別タイムラインの中期・長期の目標（期限が来ていないもの。達成済みも含む）。
    日々の目標とは別画面で開くため、閲覧数はこの API を呼んだときに記録する
    """
    client_id, is_new = get_client_id(request)
    today = get_today(client_id)

    if tag not in _VALID_TAGS:
        return JsonResponse({"error": "Invalid tag"}, status=400)

    objective_list = Objective.objects.filter(tag=tag, deadline__gte=today).order_by("deadline", "-created_at")
    for objective in objective_list:
        if objective.client_id != client_id:
            ObjectiveView.objects.get_or_create(objective=objective, client_id=client_id)

    data = {
        "tag": tag,
        "objectives": [_objective_to_dict(o, client_id, today) for o in objective_list],
    }
    response = JsonResponse(data)
    return _attach_cookie(response, client_id, is_new)
