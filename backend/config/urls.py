from django.contrib import admin
from django.urls import path, include
from django.http import JsonResponse

def home(request):
    return JsonResponse({"message": "API is running"})

urlpatterns = [
    path('', home),  # add this
    path('admin/', admin.site.urls),
    path('api/', include('core.urls')),
]
