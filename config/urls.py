"""Root URL configuration for Suhail Photography Services backend."""
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

admin.site.site_header = "Suhail Photography Studio Admin"
admin.site.site_title = "Suhail Studio"
admin.site.index_title = "Galleries, Bulk Uploads & Bookings"

urlpatterns = [
    path("admin/", admin.site.urls),
    # OpenAPI 3.0 & Swagger UI
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    # JWT Auth for studio staff & mobile uploader app
    path("api/v1/auth/token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("api/v1/auth/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    # Domain APIs
    path("api/v1/", include("apps.galleries.urls")),
    path("api/v1/", include("apps.face_search.urls")),
    path("api/v1/", include("apps.bookings.urls")),
    path("api/v1/studio/", include("apps.studio.urls")),
]
