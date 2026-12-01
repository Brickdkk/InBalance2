from django.contrib import admin
from .models import Profile, PomodoroSession, RewardRedemption, Task


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'risk_level', 'xp')
    list_filter = ('risk_level',)
    search_fields = ('user__username', 'user__email')


@admin.register(PomodoroSession)
class PomodoroSessionAdmin(admin.ModelAdmin):
    list_display = ('user', 'duration_minutes', 'completed_at')
    list_filter = ('duration_minutes', 'completed_at')
    search_fields = ('user__username',)


@admin.register(RewardRedemption)
class RewardRedemptionAdmin(admin.ModelAdmin):
    list_display = ('user', 'reward_type', 'redeemed_at')
    list_filter = ('reward_type', 'redeemed_at')
    search_fields = ('user__username',)


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ('user', 'title', 'completed', 'created_at')
    list_filter = ('completed', 'created_at')
    search_fields = ('user__username', 'title')
