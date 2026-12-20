from django.urls import path
from . import views

urlpatterns = [
    path("", views.placement_page, name="admin_placement"),
    path("api/state/", views.api_state, name="placement_api_state"),
    path("api/objects/", views.api_objects, name="placement_api_objects"),
    path("api/objects/<int:pk>/", views.api_object_detail, name="placement_api_object_detail"),
    path("api/roads/", views.api_roads, name="placement_api_roads"),
    path("api/roads/<int:pk>/", views.api_road_detail, name="placement_api_road_detail"),
    path("api/bins/<int:pk>/", views.api_bin_position, name="placement_api_bin_position"),
    path("api/optimize/", views.api_optimize, name="placement_api_optimize"),
    path("api/heatmap/", views.api_heatmap, name="placement_api_heatmap"),
    path("api/background/", views.api_background, name="placement_api_background"),
]
