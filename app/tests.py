import json
from django.test import TestCase, Client
from django.contrib.auth.models import User
from .models import Profile, PomodoroSession, RewardRedemption, Task


class InBalanceAppTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_superuser('admin_test', 'admin@test.cl', 'pass1234')
        self.student = User.objects.create_user('student_test', 'student@test.cl', 'pass1234')

    def test_profile_signal_created(self):
        self.assertTrue(Profile.objects.filter(user=self.student).exists())

    def test_views_and_spanish_locale(self):
        self.client.login(username='admin_test', password='pass1234')
        for path in ('/', '/user-dashboard/', '/admin-dashboard/', '/error/'):
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, f"Failed GET {path}")

    def test_task_crud_api(self):
        self.client.login(username='student_test', password='pass1234')
        res = self.client.post(
            '/api/tasks/',
            data=json.dumps({'title': 'Estudiar Álgebra'}),
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 201)
        task_id = res.json()['id']

        res_toggle = self.client.post(f'/api/tasks/{task_id}/toggle/')
        self.assertEqual(res_toggle.status_code, 200)
        self.assertTrue(res_toggle.json()['completed'])

        res_del = self.client.post(f'/api/tasks/{task_id}/delete/')
        self.assertEqual(res_del.status_code, 200)
        self.assertFalse(Task.objects.filter(id=task_id).exists())

    def test_pomodoro_and_reward_redemption(self):
        self.client.login(username='student_test', password='pass1234')
        self.client.post('/user-dashboard/log-pomodoro/', {'duration_minutes': 25})
        profile = Profile.objects.get(user=self.student)
        self.assertEqual(profile.xp, 50)
        self.assertEqual(PomodoroSession.objects.filter(user=self.student).count(), 1)

        self.client.post('/user-dashboard/redeem-reward/', {'reward_type': 'pausas'})
        profile.refresh_from_db()
        self.assertEqual(profile.xp, 0)
        self.assertEqual(RewardRedemption.objects.filter(user=self.student).count(), 1)

    def test_malformed_admin_api_inputs_do_not_crash(self):
        self.client.login(username='admin_test', password='pass1234')
        bad_urls = [
            '/api/month-activity/?token=bad-token',
            '/api/month-reward-detail/?token=2026-99&reward_index=abc',
            '/api/risk-detail/?risk_index=notanint',
            '/api/risk-user-rewards/?user_id=abc',
            '/api/day-pomo-detail/?day_index=abc',
            '/api/day-duration-users/?day_index=0&duration_label=bad min',
            '/api/reward-months/?reward_index=abc',
            '/api/reward-month-users/?reward_index=0&token=invalid',
        ]
        for url in bad_urls:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 400, f"Expected 400 for {url}, got {res.status_code}")

    def test_nonexistent_route_redirects_to_friendly_error_page(self):
        self.client.login(username='student_test', password='pass1234')
        res = self.client.get('/ruta-que-no-existe/', follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertIn('Ups, hubo un problema', res.content.decode('utf-8'))
