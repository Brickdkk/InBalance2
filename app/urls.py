from django.urls import path
from django.contrib.auth import views as auth_views
from . import views

urlpatterns = [
    path('', views.index, name='index'),

    # Vista de Usuario y Acciones en Base de Datos
    path('user-dashboard/', views.user_view, name='user_view'),
    path('user-dashboard/log-pomodoro/', views.log_pomodoro, name='log_pomodoro'),
    path('user-dashboard/redeem-reward/', views.redeem_reward, name='redeem_reward'),
    path('user-dashboard/update-risk/', views.update_my_risk, name='update_my_risk'),
    path('api/tasks/', views.tasks_api, name='tasks_api'),
    path('api/tasks/<int:task_id>/toggle/', views.toggle_task_api, name='toggle_task_api'),
    path('api/tasks/<int:task_id>/delete/', views.delete_task_api, name='delete_task_api'),

    # Admin Panel & Mantenedor de Usuarios (CRUD)
    path('admin-dashboard/', views.admin_view, name='admin_view'),
    path('admin-dashboard/create-user/', views.create_user, name='create_user'),
    path('admin-dashboard/edit-user/<int:user_id>/', views.edit_user, name='edit_user'),
    path('admin-dashboard/delete-user/<int:user_id>/', views.delete_user, name='delete_user'),

    # Cross-Filtering y modales
    path('api/cross-filter/', views.cross_filter_api, name='cross_filter_api'),
    path('api/user-stats/<int:user_id>/', views.user_stats_api, name='user_stats_api'),

    # Gráfico 1 (3 capas: Mes -> Recompensas en Mes -> Estudiantes)
    path('api/month-activity/', views.month_activity_api, name='month_activity_api'),
    path('api/month-reward-detail/', views.month_reward_detail_api, name='month_reward_detail_api'),

    # Gráfico 2 (Hasta 5 capas: Riesgo -> Estudiantes -> Recompensas Usuario -> Duraciones -> Sesiones)
    path('api/risk-detail/', views.risk_detail_api, name='risk_detail_api'),
    path('api/risk-user-rewards/', views.risk_user_rewards_api, name='risk_user_rewards_api'),
    path('api/risk-user-durations/', views.risk_user_durations_api, name='risk_user_durations_api'),
    path('api/risk-user-sessions/', views.risk_user_sessions_api, name='risk_user_sessions_api'),

    # Gráfico 4 (3 capas: Día -> Duración -> Estudiantes)
    path('api/day-pomo-detail/', views.day_pomo_detail_api, name='day_pomo_detail_api'),
    path('api/day-duration-users/', views.day_duration_users_api, name='day_duration_users_api'),

    # Gráfico 5 (3 capas: Recompensa -> Meses -> Estudiantes)
    path('api/reward-months/', views.reward_months_api, name='reward_months_api'),
    path('api/reward-month-users/', views.reward_month_users_api, name='reward_month_users_api'),

    # Autenticación y Errores
    path('login/', auth_views.LoginView.as_view(template_name='login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(next_page='login'), name='logout'),
    path('error/', views.error_page, name='error_page'),
]