
from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path("admin/", admin.site.urls),
    path('', include('app.urls')),
]

handler400 = 'app.views.custom_bad_request'
handler403 = 'app.views.custom_permission_denied'
handler404 = 'app.views.custom_page_not_found'
handler500 = 'app.views.custom_server_error'
