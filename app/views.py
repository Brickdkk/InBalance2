import json
from datetime import datetime, timezone as dt_timezone, timedelta
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.models import User
from django.contrib.auth.decorators import user_passes_test, login_required
from django.contrib import messages
from django.http import JsonResponse
from django.db.models import Sum, Count
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.cache import never_cache
from .models import Profile, PomodoroSession, RewardRedemption, Task

REWARD_KEYS = ['pausas', 'apuntes', 'puntos', 'libre']
REWARD_NAMES = ['Pausas Activas', 'Descarga de Apuntes', 'Puntos Extra', 'Horario Libre']
RISK_KEYS = ['low', 'medium', 'high']
RISK_NAMES = ['Bajo Riesgo', 'Riesgo Medio', 'Alto Riesgo']
DAY_NAMES = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']
MONTH_NAMES = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']


def is_admin(user):
    return user.is_authenticated and user.is_staff


def _parse_int(val, default=None):
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _parse_month_token(token):
    if not token or '-' not in token:
        return None, None
    parts = token.split('-', 1)
    year = _parse_int(parts[0])
    month = _parse_int(parts[1])
    if not year or not month or month not in range(1, 13):
        return None, None
    return year, month


def _calculate_streak(session_dates, today):
    if not session_dates:
        return 0
    cursor = today if today in session_dates else (today - timedelta(days=1))
    if cursor not in session_dates:
        return 0
    streak = 0
    while cursor in session_dates:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def _get_last_6_months(today):
    months = []
    current_month = today.month
    current_year = today.year
    for i in range(5, -1, -1):
        target_month = current_month - i
        target_year = current_year
        while target_month <= 0:
            target_month += 12
            target_year -= 1
        if target_month == 12:
            cutoff_date = datetime(target_year + 1, 1, 1, tzinfo=dt_timezone.utc)
        else:
            cutoff_date = datetime(target_year, target_month + 1, 1, tzinfo=dt_timezone.utc)
        months.append({
            'year': target_year,
            'month': target_month,
            'label': MONTH_NAMES[target_month - 1],
            'token': f"{target_year}-{target_month:02d}",
            'cutoff': cutoff_date,
        })
    return months


def _apply_cross_filter_querysets(filter_type, filter_value, today):
    users_qs = User.objects.all()
    pomos_qs = PomodoroSession.objects.all()
    rewards_qs = RewardRedemption.objects.all()
    badge_label = "Vista Global (Todos los datos)"

    if filter_type == 'risk' and filter_value in RISK_KEYS:
        risk_map = dict(zip(RISK_KEYS, RISK_NAMES))
        users_qs = users_qs.filter(profile__risk_level=filter_value)
        pomos_qs = pomos_qs.filter(user__in=users_qs)
        rewards_qs = rewards_qs.filter(user__in=users_qs)
        badge_label = f"Segmento: {risk_map[filter_value]}"

    elif filter_type == 'reward' and filter_value in REWARD_KEYS:
        reward_map = dict(zip(REWARD_KEYS, REWARD_NAMES))
        user_ids = RewardRedemption.objects.filter(reward_type=filter_value).values_list('user_id', flat=True).distinct()
        users_qs = users_qs.filter(id__in=user_ids)
        pomos_qs = pomos_qs.filter(user__in=users_qs)
        rewards_qs = rewards_qs.filter(user__in=users_qs)
        badge_label = f"Estudiantes que canjearon: {reward_map[filter_value]}"

    elif filter_type == 'day':
        try:
            day_idx = int(filter_value)
            if day_idx not in range(7):
                raise ValueError
            seven_days_ago = today - timedelta(days=6)
            matching_user_ids = [
                s.user_id for s in PomodoroSession.objects.filter(completed_at__date__gte=seven_days_ago)
                if s.completed_at.weekday() == day_idx
            ]
            users_qs = users_qs.filter(id__in=set(matching_user_ids))
            pomos_qs = pomos_qs.filter(user__in=users_qs)
            rewards_qs = rewards_qs.filter(user__in=users_qs)
            badge_label = f"Activos el día: {DAY_NAMES[day_idx]}"
        except ValueError:
            pass

    return users_qs, pomos_qs, rewards_qs, badge_label


@never_cache
@csrf_protect
@login_required
def index(request):
    get_token(request)
    profile, _ = Profile.objects.get_or_create(user=request.user)
    today = timezone.now().date()
    sessions = PomodoroSession.objects.filter(user=request.user).order_by('-completed_at')
    today_sessions = sessions.filter(completed_at__date=today)
    today_pomos_count = today_sessions.count()
    today_minutes = today_sessions.aggregate(Sum('duration_minutes'))['duration_minutes__sum'] or 0

    daily_goal_minutes = 100
    daily_goal_pct = min(100, round((today_minutes / daily_goal_minutes) * 100))

    start_of_week = today - timedelta(days=today.weekday())
    this_week_hours = [0.0] * 7
    for s in sessions.filter(completed_at__date__gte=start_of_week):
        s_date = s.completed_at.date()
        hrs = s.duration_minutes / 60
        this_week_hours[s_date.weekday()] = round(this_week_hours[s_date.weekday()] + hrs, 1)

    user_tasks = list(Task.objects.filter(user=request.user).values('id', 'title', 'completed'))
    total_tasks_count = len(user_tasks)
    completed_tasks_count = sum(1 for t in user_tasks if t['completed'])
    pending_tasks_count = total_tasks_count - completed_tasks_count
    tasks_pct = round((completed_tasks_count / total_tasks_count) * 100) if total_tasks_count > 0 else 0

    all_profiles = list(Profile.objects.select_related('user').order_by('-xp'))
    total_students = len(all_profiles)
    user_rank = 1
    for idx, p in enumerate(all_profiles, start=1):
        if p.user_id == request.user.id:
            user_rank = idx
            break

    leaderboard = []
    for idx, p in enumerate(all_profiles[:5], start=1):
        uname = p.user.username
        initials = uname[:2].upper() if len(uname) >= 2 else uname.upper()
        leaderboard.append({
            'rank': idx,
            'username': uname,
            'initials': initials,
            'xp': p.xp,
            'level': (p.xp // 500) + 1,
            'is_me': p.user_id == request.user.id,
        })

    rewards_catalog = [
        {'key': 'pausas', 'name': 'Pausas Activas', 'cost': 50, 'can_afford': profile.xp >= 50},
        {'key': 'puntos', 'name': 'Puntos Extra (+150 XP)', 'cost': 80, 'can_afford': profile.xp >= 80},
        {'key': 'apuntes', 'name': 'Descarga de Apuntes', 'cost': 100, 'can_afford': profile.xp >= 100},
        {'key': 'libre', 'name': 'Horario Libre', 'cost': 200, 'can_afford': profile.xp >= 200},
    ]

    recent_sessions = sessions[:5]
    recent_redemptions = RewardRedemption.objects.filter(user=request.user).order_by('-redeemed_at')[:5]

    context = {
        'profile': profile,
        'today_pomos_count': today_pomos_count,
        'today_minutes': today_minutes,
        'daily_goal_minutes': daily_goal_minutes,
        'daily_goal_pct': daily_goal_pct,
        'this_week_hours_json': json.dumps(this_week_hours),
        'this_week_total': round(sum(this_week_hours), 1),
        'tasks_json': json.dumps(user_tasks),
        'total_tasks_count': total_tasks_count,
        'completed_tasks_count': completed_tasks_count,
        'pending_tasks_count': pending_tasks_count,
        'tasks_pct': tasks_pct,
        'leaderboard': leaderboard,
        'user_rank': user_rank,
        'total_students': total_students,
        'rewards_catalog': rewards_catalog,
        'recent_sessions': recent_sessions,
        'recent_redemptions': recent_redemptions,
    }
    return render(request, 'index.html', context)


# ==============================================================================
# VISTA DE USUARIO (DASHBOARD TAILWIND)
# ==============================================================================

@never_cache
@csrf_protect
@login_required
def user_view(request):
    get_token(request)
    profile, _ = Profile.objects.get_or_create(user=request.user)
    sessions = PomodoroSession.objects.filter(user=request.user).order_by('-completed_at')
    redemptions = RewardRedemption.objects.filter(user=request.user).order_by('-redeemed_at')

    total_pomos = sessions.count()
    total_minutes = sessions.aggregate(Sum('duration_minutes'))['duration_minutes__sum'] or 0
    study_hours = round(total_minutes / 60, 1)

    level = (profile.xp // 500) + 1
    next_level_xp = level * 500
    xp_progress_pct = min(100, round(((profile.xp % 500) / 500) * 100, 1))

    today = timezone.now().date()
    start_of_week = today - timedelta(days=today.weekday())
    start_of_last_week = start_of_week - timedelta(days=7)

    this_week_hours = [0.0] * 7
    last_week_hours = [0.0] * 7

    for s in sessions.filter(completed_at__date__gte=start_of_last_week):
        s_date = s.completed_at.date()
        hrs = round(s.duration_minutes / 60, 2)
        if s_date >= start_of_week:
            this_week_hours[s_date.weekday()] = round(this_week_hours[s_date.weekday()] + hrs, 1)
        elif s_date >= start_of_last_week:
            last_week_hours[s_date.weekday()] = round(last_week_hours[s_date.weekday()] + hrs, 1)

    start_of_30_days = today - timedelta(days=29)
    month_day_map = {}
    for s in sessions.filter(completed_at__date__gte=start_of_30_days):
        s_date = s.completed_at.date()
        month_day_map[s_date] = month_day_map.get(s_date, 0.0) + (s.duration_minutes / 60)

    month_labels = []
    month_hours = []
    for offset in range(29, -1, -1):
        d = today - timedelta(days=offset)
        month_labels.append(d.strftime('%d/%m'))
        month_hours.append(round(month_day_map.get(d, 0.0), 1))

    user_tasks = list(Task.objects.filter(user=request.user).values('id', 'title', 'completed'))
    pending_tasks_count = sum(1 for t in user_tasks if not t['completed'])

    session_dates = {s.completed_at.date() for s in sessions}
    streak_days = _calculate_streak(session_dates, today)
    pomo_program_pct = min(100, round((total_pomos / 20) * 100))
    deep_sessions_count = sessions.filter(duration_minutes__gte=45).count()
    deep_program_pct = min(100, round((deep_sessions_count / 10) * 100))

    all_profiles = list(Profile.objects.select_related('user').order_by('-xp'))
    total_students = len(all_profiles)
    user_rank = 1
    for idx, p in enumerate(all_profiles, start=1):
        if p.user_id == request.user.id:
            user_rank = idx
            break

    leaderboard = []
    for idx, p in enumerate(all_profiles[:5], start=1):
        uname = p.user.username
        initials = uname[:2].upper() if len(uname) >= 2 else uname.upper()
        leaderboard.append({
            'rank': idx,
            'username': uname,
            'initials': initials,
            'xp': p.xp,
            'level': (p.xp // 500) + 1,
            'is_me': p.user_id == request.user.id,
        })

    rewards_catalog = [
        {'key': 'pausas', 'name': 'Pausas Activas', 'desc': '10 min extra de descanso guiado', 'cost': 50, 'icon': 'fa-mug-hot'},
        {'key': 'apuntes', 'name': 'Descarga de Apuntes', 'desc': 'Acceso a resúmenes verificados', 'cost': 100, 'icon': 'fa-file-lines'},
        {'key': 'puntos', 'name': 'Puntos Extra (+150 XP)', 'desc': 'Bonificación directa a tu perfil', 'cost': 80, 'icon': 'fa-bolt'},
        {'key': 'libre', 'name': 'Horario Libre', 'desc': 'Bloque flexible sin penalización', 'cost': 200, 'icon': 'fa-calendar-check'},
    ]

    username = request.user.username
    initials = username[:2].upper() if len(username) >= 2 else username.upper()

    context = {
        'profile': profile,
        'initials': initials,
        'level': level,
        'next_level_xp': next_level_xp,
        'xp_progress_pct': xp_progress_pct,
        'total_pomos': total_pomos,
        'study_hours': study_hours,
        'streak_days': streak_days,
        'pomo_program_pct': pomo_program_pct,
        'deep_sessions_count': deep_sessions_count,
        'deep_program_pct': deep_program_pct,
        'this_week_total': round(sum(this_week_hours), 1),
        'this_week_hours_json': json.dumps(this_week_hours),
        'last_week_hours_json': json.dumps(last_week_hours),
        'month_labels_json': json.dumps(month_labels),
        'month_hours_json': json.dumps(month_hours),
        'tasks_json': json.dumps(user_tasks),
        'pending_tasks_count': pending_tasks_count,
        'user_rank': user_rank,
        'total_students': total_students,
        'leaderboard': leaderboard,
        'recent_sessions': sessions[:6],
        'recent_redemptions': redemptions[:6],
        'rewards_catalog': rewards_catalog,
    }
    return render(request, 'user.html', context)


@csrf_protect
@login_required
def log_pomodoro(request):
    if request.method == 'POST':
        try:
            duration = int(request.POST.get('duration_minutes', 25))
        except ValueError:
            duration = 25

        duration = max(5, min(300, duration))
        earned_xp = duration * 2

        PomodoroSession.objects.create(
            user=request.user,
            duration_minutes=duration,
            completed_at=timezone.now()
        )

        profile, _ = Profile.objects.get_or_create(user=request.user)
        profile.xp += earned_xp
        profile.save()

        messages.success(request, f"¡Sesión de {duration} min guardada! Ganaste +{earned_xp} XP.")
    return redirect('user_view')


@csrf_protect
@login_required
def redeem_reward(request):
    if request.method == 'POST':
        reward_type = request.POST.get('reward_type', '')
        costs = {
            'pausas': 50,
            'apuntes': 100,
            'puntos': 80,
            'libre': 200,
        }

        if reward_type not in costs:
            messages.error(request, "Recompensa no válida.")
            return redirect('user_view')

        profile, _ = Profile.objects.get_or_create(user=request.user)
        cost = costs[reward_type]

        if profile.xp < cost:
            messages.error(request, f"XP insuficiente: necesitas {cost} XP y tienes {profile.xp} XP.")
            return redirect('user_view')

        profile.xp -= cost
        if reward_type == 'puntos':
            profile.xp += 150
        profile.save()

        redemption = RewardRedemption.objects.create(
            user=request.user,
            reward_type=reward_type,
            redeemed_at=timezone.now()
        )

        messages.success(request, f"¡Canjeaste '{redemption.get_reward_type_display()}' por {cost} XP!")
    return redirect('user_view')


@csrf_protect
@login_required
def update_my_risk(request):
    if request.method == 'POST':
        risk_level = request.POST.get('risk_level', 'low')
        if risk_level in RISK_KEYS:
            profile, _ = Profile.objects.get_or_create(user=request.user)
            profile.risk_level = risk_level
            profile.save()
            messages.success(request, "Estado de carga académica actualizado.")
    return redirect('user_view')


@csrf_protect
@login_required
def tasks_api(request):
    if request.method == 'POST':
        try:
            payload = json.loads(request.body.decode('utf-8')) if request.body else {}
        except (ValueError, UnicodeDecodeError):
            payload = {}
        title = (payload.get('title') or request.POST.get('title') or '').strip()
        if not title:
            return JsonResponse({'error': 'El título no puede estar vacío.'}, status=400)
        task = Task.objects.create(user=request.user, title=title[:200])
        return JsonResponse({
            'id': task.id,
            'title': task.title,
            'completed': task.completed,
        }, status=201)

    tasks_list = list(Task.objects.filter(user=request.user).values('id', 'title', 'completed'))
    return JsonResponse({'tasks': tasks_list})


@csrf_protect
@login_required
def toggle_task_api(request, task_id):
    if request.method != 'POST':
        return JsonResponse({'error': 'Método no permitido.'}, status=405)
    task = get_object_or_404(Task, id=task_id, user=request.user)
    task.completed = not task.completed
    task.save()
    return JsonResponse({'id': task.id, 'title': task.title, 'completed': task.completed})


@csrf_protect
@login_required
def delete_task_api(request, task_id):
    if request.method != 'POST':
        return JsonResponse({'error': 'Método no permitido.'}, status=405)
    task = get_object_or_404(Task, id=task_id, user=request.user)
    task.delete()
    return JsonResponse({'deleted': True, 'id': task_id})


# ==============================================================================
# PANEL DE ADMINISTRADOR: 6 GRÁFICOS ENLAZADOS (3 CON CAPAS, 3 DIRECTOS)
# ==============================================================================

def _build_dashboard_metrics(users_qs, pomos_qs, rewards_qs, today):
    total_users = users_qs.count()
    risk_low = Profile.objects.filter(user__in=users_qs, risk_level='low').count()
    risk_med = Profile.objects.filter(user__in=users_qs, risk_level='medium').count()
    risk_high = Profile.objects.filter(user__in=users_qs, risk_level='high').count()

    # Gráfico 3: XP total acumulado por nivel de riesgo en el segmento
    xp_by_risk = [
        Profile.objects.filter(user__in=users_qs, risk_level=rk).aggregate(Sum('xp'))['xp__sum'] or 0
        for rk in RISK_KEYS
    ]

    seven_days_ago = today - timedelta(days=6)
    recent_pomos = pomos_qs.filter(completed_at__date__gte=seven_days_ago)

    pomo_counts_by_day = [0] * 7
    minutes_by_day = [0] * 7
    for session in recent_pomos:
        wday = session.completed_at.weekday()
        pomo_counts_by_day[wday] += 1
        minutes_by_day[wday] += session.duration_minutes

    total_pomodoros = pomos_qs.count()

    rewards_data = [
        rewards_qs.filter(reward_type=key).count()
        for key in REWARD_KEYS
    ]
    total_rewards = sum(rewards_data)

    months_meta = _get_last_6_months(today)
    growth_labels = [m['label'] for m in months_meta]
    month_tokens = [m['token'] for m in months_meta]
    growth_counts = [
        users_qs.filter(date_joined__lt=m['cutoff']).count()
        for m in months_meta
    ]

    return {
        'total_users': total_users,
        'risk_low': risk_low,
        'risk_med': risk_med,
        'risk_high': risk_high,
        'xp_by_risk': xp_by_risk,
        'total_pomodoros': total_pomodoros,
        'total_rewards': total_rewards,
        'growth_labels': growth_labels,
        'growth_counts': growth_counts,
        'month_tokens': month_tokens,
        'pomo_counts_by_day': pomo_counts_by_day,
        'minutes_by_day': minutes_by_day,
        'rewards_data': rewards_data,
    }


@never_cache
@csrf_protect
@user_passes_test(is_admin, login_url='login')
def admin_view(request):
    get_token(request)
    users = User.objects.select_related('profile').order_by('-date_joined')
    today = timezone.now().date()
    metrics = _build_dashboard_metrics(
        users,
        PomodoroSession.objects.all(),
        RewardRedemption.objects.all(),
        today
    )

    context = {
        'users': users,
        'total_users': metrics['total_users'],
        'risk_high': metrics['risk_high'],
        'risk_med': metrics['risk_med'],
        'risk_low': metrics['risk_low'],
        'xp_by_risk_json': json.dumps(metrics['xp_by_risk']),
        'total_pomodoros': metrics['total_pomodoros'],
        'total_rewards': metrics['total_rewards'],
        'growth_labels_json': json.dumps(metrics['growth_labels']),
        'growth_data_json': json.dumps(metrics['growth_counts']),
        'month_tokens_json': json.dumps(metrics['month_tokens']),
        'pomos_data_json': json.dumps(metrics['pomo_counts_by_day']),
        'minutes_by_day_json': json.dumps(metrics['minutes_by_day']),
        'rewards_data_json': json.dumps(metrics['rewards_data']),
    }
    return render(request, 'admin.html', context)


@user_passes_test(is_admin, login_url='login')
def cross_filter_api(request):
    filter_type = request.GET.get('type', 'all')
    filter_value = request.GET.get('value', '')
    today = timezone.now().date()

    users_qs, pomos_qs, rewards_qs, badge_label = _apply_cross_filter_querysets(filter_type, filter_value, today)
    metrics = _build_dashboard_metrics(users_qs, pomos_qs, rewards_qs, today)
    metrics['filter_label'] = badge_label
    return JsonResponse(metrics)


@user_passes_test(is_admin, login_url='login')
def user_stats_api(request, user_id):
    target_user = get_object_or_404(User.objects.select_related('profile'), id=user_id)
    profile = getattr(target_user, 'profile', None)

    total_pomos = PomodoroSession.objects.filter(user=target_user).count()
    total_minutes = PomodoroSession.objects.filter(user=target_user).aggregate(Sum('duration_minutes'))['duration_minutes__sum'] or 0
    total_rewards = RewardRedemption.objects.filter(user=target_user).count()

    recent_sessions = list(
        PomodoroSession.objects.filter(user=target_user)
        .order_by('-completed_at')[:5]
        .values('completed_at', 'duration_minutes')
    )

    formatted_sessions = [
        {
            'date': s['completed_at'].strftime('%d/%m/%Y %H:%M'),
            'duration': s['duration_minutes']
        }
        for s in recent_sessions
    ]

    return JsonResponse({
        'username': target_user.username,
        'email': target_user.email or 'Sin correo',
        'date_joined': target_user.date_joined.strftime('%d/%m/%Y %H:%M'),
        'role': 'Superadmin' if target_user.is_superuser else ('Staff Admin' if target_user.is_staff else 'Estudiante'),
        'risk_level': profile.risk_level if profile else 'low',
        'xp': profile.xp if profile else 0,
        'total_pomos': total_pomos,
        'study_hours': round(total_minutes / 60, 1),
        'total_rewards': total_rewards,
        'recent_sessions': formatted_sessions
    })


# ==============================================================================
# GRÁFICO 1 (3 CAPAS): MES -> RECOMPENSAS DEL MES -> ESTUDIANTES
# ==============================================================================

@user_passes_test(is_admin, login_url='login')
def month_activity_api(request):
    month_token = request.GET.get('token')
    month_label = request.GET.get('label', 'Mes')

    year, month = _parse_month_token(month_token)
    if not year:
        return JsonResponse({'error': 'Token inválido o faltante'}, status=400)

    new_users = User.objects.filter(date_joined__year=year, date_joined__month=month).count()
    total_pomos = PomodoroSession.objects.filter(completed_at__year=year, completed_at__month=month).count()
    month_rewards_qs = RewardRedemption.objects.filter(redeemed_at__year=year, redeemed_at__month=month)
    total_rewards = month_rewards_qs.count()

    reward_breakdown = [
        month_rewards_qs.filter(reward_type=key).count()
        for key in REWARD_KEYS
    ]

    return JsonResponse({
        'token': month_token,
        'month_label': f"{month_label} {year}",
        'new_users': new_users,
        'total_pomos': total_pomos,
        'total_rewards': total_rewards,
        'reward_breakdown': reward_breakdown
    })


@user_passes_test(is_admin, login_url='login')
def month_reward_detail_api(request):
    month_token = request.GET.get('token')
    reward_index = _parse_int(request.GET.get('reward_index'), -1)
    year, month = _parse_month_token(month_token)

    if not year or reward_index not in range(len(REWARD_KEYS)):
        return JsonResponse({'error': 'Parámetros inválidos'}, status=400)

    selected_key = REWARD_KEYS[reward_index]
    selected_name = REWARD_NAMES[reward_index]

    user_counts = (
        RewardRedemption.objects.filter(
            redeemed_at__year=year,
            redeemed_at__month=month,
            reward_type=selected_key
        )
        .values('user__username')
        .annotate(total=Count('id'))
        .order_by('-total')
    )

    labels = [item['user__username'] for item in user_counts]
    counts = [item['total'] for item in user_counts]

    return JsonResponse({
        'reward_name': selected_name,
        'month_token': month_token,
        'labels': labels,
        'counts': counts,
        'total_claims': sum(counts)
    })


# ==============================================================================
# GRÁFICO 2 (HASTA 5 CAPAS):
# C1 Riesgo -> C2 Estudiantes -> C3 Recompensas Usuario -> C4 Duraciones -> C5 Sesiones
# ==============================================================================

@user_passes_test(is_admin, login_url='login')
def risk_detail_api(request):
    risk_index = _parse_int(request.GET.get('risk_index'), -1)
    if risk_index not in range(len(RISK_KEYS)):
        return JsonResponse({'error': 'Índice inválido'}, status=400)

    key = RISK_KEYS[risk_index]
    profiles = list(
        Profile.objects.select_related('user')
        .filter(risk_level=key)
        .annotate(pomo_total=Count('user__pomodoros'))
    )

    labels = [p.user.username for p in profiles]
    user_ids = [p.user.id for p in profiles]
    pomo_counts = [p.pomo_total for p in profiles]
    total_xp = sum(p.xp for p in profiles)

    avg_xp = round(total_xp / len(profiles), 1) if profiles else 0

    return JsonResponse({
        'risk_name': RISK_NAMES[risk_index],
        'risk_key': key,
        'user_count': len(profiles),
        'avg_xp': avg_xp,
        'labels': labels,
        'user_ids': user_ids,
        'pomo_counts': pomo_counts
    })


@user_passes_test(is_admin, login_url='login')
def risk_user_rewards_api(request):
    user_id = _parse_int(request.GET.get('user_id'))
    if not user_id:
        return JsonResponse({'error': 'Falta user_id'}, status=400)

    target_user = get_object_or_404(User.objects.select_related('profile'), id=user_id)
    profile = getattr(target_user, 'profile', None)
    user_rewards_qs = RewardRedemption.objects.filter(user=target_user)
    counts = [user_rewards_qs.filter(reward_type=k).count() for k in REWARD_KEYS]

    return JsonResponse({
        'user_id': target_user.id,
        'username': target_user.username,
        'xp': profile.xp if profile else 0,
        'labels': REWARD_NAMES,
        'counts': counts,
        'total_rewards': sum(counts)
    })


@user_passes_test(is_admin, login_url='login')
def risk_user_durations_api(request):
    user_id = _parse_int(request.GET.get('user_id'))
    if not user_id:
        return JsonResponse({'error': 'Falta user_id'}, status=400)

    target_user = get_object_or_404(User, id=user_id)
    sessions = list(PomodoroSession.objects.filter(user=target_user).order_by('-completed_at'))

    buckets = {}
    total_minutes = 0
    for s in sessions:
        label = f"{s.duration_minutes} min"
        buckets[label] = buckets.get(label, 0) + 1
        total_minutes += s.duration_minutes

    sorted_labels = sorted(buckets.keys(), key=lambda x: int(x.split()[0]))
    sorted_counts = [buckets[k] for k in sorted_labels]

    return JsonResponse({
        'user_id': target_user.id,
        'username': target_user.username,
        'total_sessions': len(sessions),
        'total_hours': round(total_minutes / 60, 1),
        'labels': sorted_labels,
        'counts': sorted_counts
    })


@user_passes_test(is_admin, login_url='login')
def risk_user_sessions_api(request):
    user_id = _parse_int(request.GET.get('user_id'))
    duration_label = request.GET.get('duration_label', '')
    if not user_id:
        return JsonResponse({'error': 'Falta user_id'}, status=400)

    target_user = get_object_or_404(User, id=user_id)
    qs = PomodoroSession.objects.filter(user=target_user).order_by('-completed_at')

    if duration_label and duration_label.endswith(' min'):
        mins = _parse_int(duration_label.replace(' min', '').strip())
        if mins is not None:
            qs = qs.filter(duration_minutes=mins)

    recent = list(qs[:10])[::-1]
    labels = [s.completed_at.strftime('%d/%m %H:%M') for s in recent]
    minutes = [s.duration_minutes for s in recent]

    return JsonResponse({
        'user_id': target_user.id,
        'username': target_user.username,
        'duration_filter': duration_label or 'Todas las duraciones',
        'labels': labels,
        'minutes': minutes,
        'sessions_count': len(recent)
    })


# ==============================================================================
# GRÁFICO 4 (3 CAPAS): DÍA -> DURACIÓN -> ESTUDIANTES DEL DÍA/DURACIÓN
# ==============================================================================

@user_passes_test(is_admin, login_url='login')
def day_pomo_detail_api(request):
    day_index = _parse_int(request.GET.get('day_index'), -1)
    if day_index not in range(7):
        return JsonResponse({'error': 'Día inválido'}, status=400)

    today = timezone.now().date()
    seven_days_ago = today - timedelta(days=6)
    recent_pomos = PomodoroSession.objects.filter(completed_at__date__gte=seven_days_ago)

    duration_buckets = {}
    total_minutes = 0
    count = 0

    for s in recent_pomos:
        if s.completed_at.weekday() == day_index:
            label = f"{s.duration_minutes} min"
            duration_buckets[label] = duration_buckets.get(label, 0) + 1
            total_minutes += s.duration_minutes
            count += 1

    sorted_labels = sorted(duration_buckets.keys(), key=lambda x: int(x.split()[0]))
    sorted_counts = [duration_buckets[k] for k in sorted_labels]

    return JsonResponse({
        'day_index': day_index,
        'day_name': DAY_NAMES[day_index],
        'total_sessions': count,
        'total_hours': round(total_minutes / 60, 1),
        'labels': sorted_labels,
        'counts': sorted_counts
    })


@user_passes_test(is_admin, login_url='login')
def day_duration_users_api(request):
    day_index = _parse_int(request.GET.get('day_index'), -1)
    duration_label = request.GET.get('duration_label', '')
    target_minutes = _parse_int(duration_label.replace(' min', '').strip()) if duration_label.endswith(' min') else None

    if day_index not in range(7) or target_minutes is None:
        return JsonResponse({'error': 'Parámetros inválidos'}, status=400)

    today = timezone.now().date()
    seven_days_ago = today - timedelta(days=6)

    user_session_counts = {}
    for s in PomodoroSession.objects.select_related('user').filter(
        completed_at__date__gte=seven_days_ago,
        duration_minutes=target_minutes
    ):
        if s.completed_at.weekday() == day_index:
            uname = s.user.username
            user_session_counts[uname] = user_session_counts.get(uname, 0) + 1

    ordered = sorted(user_session_counts.items(), key=lambda item: item[1], reverse=True)
    labels = [item[0] for item in ordered]
    counts = [item[1] for item in ordered]

    return JsonResponse({
        'day_name': DAY_NAMES[day_index],
        'duration_label': duration_label,
        'labels': labels,
        'counts': counts,
        'total_sessions': sum(counts)
    })


# ==============================================================================
# GRÁFICO 5 (3 CAPAS): RECOMPENSA -> MESES -> ESTUDIANTES DEL MES
# ==============================================================================

@user_passes_test(is_admin, login_url='login')
def reward_months_api(request):
    reward_index = _parse_int(request.GET.get('reward_index'), -1)
    if reward_index not in range(len(REWARD_KEYS)):
        return JsonResponse({'error': 'Recompensa inválida'}, status=400)

    key = REWARD_KEYS[reward_index]
    name = REWARD_NAMES[reward_index]
    today = timezone.now().date()
    months_meta = _get_last_6_months(today)

    labels = [m['label'] for m in months_meta]
    tokens = [m['token'] for m in months_meta]
    counts = [
        RewardRedemption.objects.filter(
            reward_type=key,
            redeemed_at__year=m['year'],
            redeemed_at__month=m['month']
        ).count()
        for m in months_meta
    ]

    return JsonResponse({
        'reward_index': reward_index,
        'reward_key': key,
        'reward_name': name,
        'labels': labels,
        'tokens': tokens,
        'counts': counts,
        'total_claims': sum(counts)
    })


@user_passes_test(is_admin, login_url='login')
def reward_month_users_api(request):
    reward_index = _parse_int(request.GET.get('reward_index'), -1)
    month_token = request.GET.get('token', '')
    year, month = _parse_month_token(month_token)

    if reward_index not in range(len(REWARD_KEYS)) or not year:
        return JsonResponse({'error': 'Parámetros inválidos'}, status=400)

    key = REWARD_KEYS[reward_index]
    name = REWARD_NAMES[reward_index]

    user_counts = (
        RewardRedemption.objects.filter(
            reward_type=key,
            redeemed_at__year=year,
            redeemed_at__month=month
        )
        .values('user__username')
        .annotate(total=Count('id'))
        .order_by('-total')
    )

    labels = [item['user__username'] for item in user_counts]
    counts = [item['total'] for item in user_counts]

    return JsonResponse({
        'reward_name': name,
        'month_token': month_token,
        'labels': labels,
        'counts': counts,
        'total_claims': sum(counts)
    })


# ==============================================================================
# MANTENEDOR DE USUARIOS (CREATE, UPDATE, DELETE)
# ==============================================================================

@csrf_protect
@user_passes_test(is_admin, login_url='login')
def create_user(request):
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '').strip()
        role = request.POST.get('role', 'student')
        risk_level = request.POST.get('risk_level', 'low')
        if risk_level not in RISK_KEYS:
            risk_level = 'low'
        xp = _parse_int(request.POST.get('xp'), 0) or 0

        if not username or not password:
            messages.error(request, "El nombre de usuario y la contraseña son obligatorios.")
            return redirect('admin_view')

        if User.objects.filter(username=username).exists():
            messages.error(request, f"El usuario '{username}' ya existe en la base de datos.")
            return redirect('admin_view')

        new_user = User.objects.create_user(username=username, email=email, password=password)

        if role == 'superuser':
            new_user.is_staff = True
            new_user.is_superuser = True
        elif role == 'staff':
            new_user.is_staff = True
            new_user.is_superuser = False
        else:
            new_user.is_staff = False
            new_user.is_superuser = False
        new_user.save()

        profile, _ = Profile.objects.get_or_create(user=new_user)
        profile.risk_level = risk_level
        profile.xp = max(0, xp)
        profile.save()

        messages.success(request, f"Cuenta '{username}' creada correctamente en la base de datos.")
    return redirect('admin_view')


@csrf_protect
@user_passes_test(is_admin, login_url='login')
def edit_user(request, user_id):
    if request.method == 'POST':
        target_user = get_object_or_404(User, id=user_id)
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()
        new_password = request.POST.get('password', '').strip()
        role = request.POST.get('role', 'student')
        risk_level = request.POST.get('risk_level', 'low')
        if risk_level not in RISK_KEYS:
            risk_level = 'low'
        xp = _parse_int(request.POST.get('xp'), 0) or 0

        if not username:
            messages.error(request, "El nombre de usuario no puede quedar vacío.")
            return redirect('admin_view')

        if User.objects.filter(username=username).exclude(id=target_user.id).exists():
            messages.error(request, f"Ya existe otra cuenta con el nombre '{username}'.")
            return redirect('admin_view')

        target_user.username = username
        target_user.email = email

        if new_password:
            target_user.set_password(new_password)

        if target_user == request.user and role == 'student':
            messages.warning(request, "No puedes quitarte tus propios permisos de administrador en la sesión activa.")
        else:
            if role == 'superuser':
                target_user.is_staff = True
                target_user.is_superuser = True
            elif role == 'staff':
                target_user.is_staff = True
                target_user.is_superuser = False
            else:
                target_user.is_staff = False
                target_user.is_superuser = False

        target_user.save()
        if new_password and target_user == request.user:
            update_session_auth_hash(request, target_user)

        profile, _ = Profile.objects.get_or_create(user=target_user)
        profile.risk_level = risk_level
        profile.xp = max(0, xp)
        profile.save()

        messages.success(request, f"Cuenta '{username}' actualizada correctamente.")
    return redirect('admin_view')


@csrf_protect
@user_passes_test(is_admin, login_url='login')
def delete_user(request, user_id):
    if request.method == 'POST':
        user_to_delete = get_object_or_404(User, id=user_id)
        if user_to_delete == request.user:
            messages.error(request, "No puedes eliminar tu propia cuenta de administrador.")
        else:
            username = user_to_delete.username
            user_to_delete.delete()
            messages.success(request, f"Usuario '{username}' eliminado correctamente de la base de datos.")
    return redirect('admin_view')


# ==============================================================================
# MANEJO AMIGABLE DE ERRORES
# ==============================================================================

def error_page(request):
    return render(request, 'error.html', {
        'error_message': 'Algo no salió como esperábamos. Puedes volver al inicio o intentar nuevamente.'
    })


def custom_bad_request(request, exception=None):
    return redirect('error_page')


def custom_permission_denied(request, exception=None):
    return redirect('error_page')


def custom_page_not_found(request, exception=None):
    return redirect('error_page')


def custom_server_error(request):
    return render(request, 'error.html', {
        'error_message': 'Ocurrió un error interno en el servidor. Inténtalo nuevamente.'
    }, status=500)