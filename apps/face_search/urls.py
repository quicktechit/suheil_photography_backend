from django.urls import path
from apps.face_search.views import FaceSearchView

urlpatterns = [
    path("face-search/", FaceSearchView.as_view(), name="face-search"),
]
