from django.db import models


OBJECT_TYPES = {
    "gate": {"label": "Entry / Exit Gate", "default_weight": 2.0, "icon": "G"},
    "lecture_building": {"label": "Lecture Building", "default_weight": 5.0, "icon": "L"},
    "cafeteria": {"label": "Cafeteria", "default_weight": 8.0, "icon": "C"},
    "supermarket": {"label": "Campus Market", "default_weight": 6.0, "icon": "M"},
    "gathering_area": {"label": "Gathering Area", "default_weight": 7.0, "icon": "S"},
    "dormitory": {"label": "Dormitory", "default_weight": 6.0, "icon": "D"},
    "library": {"label": "Library", "default_weight": 4.0, "icon": "B"},
    "sports_field": {"label": "Sports Area", "default_weight": 5.0, "icon": "F"},
    "mosque": {"label": "Prayer Hall", "default_weight": 3.0, "icon": "P"},
    "admin_building": {"label": "Admin Building", "default_weight": 3.0, "icon": "A"},
    "roundabout": {"label": "Junction / Roundabout", "default_weight": 0.0, "icon": "J"},
}


class CampusObject(models.Model):
    obj_type = models.CharField(max_length=32)
    label = models.CharField(max_length=100, blank=True, default="")
    x = models.FloatField()
    y = models.FloatField()
    weight = models.FloatField(default=5.0)  # ASSUMED admin-set demand weight (C16)
    is_demo = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.label or self.obj_type} ({self.x:.0f}, {self.y:.0f})"


class CampusRoad(models.Model):
    from_object = models.ForeignKey(CampusObject, on_delete=models.CASCADE, related_name="roads_from")
    to_object = models.ForeignKey(CampusObject, on_delete=models.CASCADE, related_name="roads_to")
    length_m = models.FloatField()
    is_demo = models.BooleanField(default=False)

    def __str__(self):
        return f"Road {self.from_object_id} <-> {self.to_object_id} ({self.length_m:.1f}m)"


class OptimizationRun(models.Model):
    k_value = models.PositiveIntegerField()
    avg_walk_distance_m = models.FloatField(default=0.0)
    method_used = models.CharField(max_length=48)
    suggested_bins_json = models.JSONField(default=list)
    is_demo = models.BooleanField(default=False)
    run_at = models.DateTimeField(auto_now_add=True)
