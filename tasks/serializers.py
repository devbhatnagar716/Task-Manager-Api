from rest_framework import serializers

from .models import Task


class TaskSerializer(serializers.ModelSerializer):
    class Meta:
        model = Task
        fields = [
            "id", "title", "description", "completed", "due_date",
            "priority", "parent", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        extra_kwargs = {
            "title": {"error_messages": {"blank": "must not be empty", "required": "is required", "null": "must not be empty"}},
            "description": {"error_messages": {"blank": "must not be empty", "required": "is required", "null": "must not be empty"}},
        }

    def to_internal_value(self, data):
        # DRF's BooleanField accepts "true", 1, "yes"... the brief wants a real boolean.
        if isinstance(data, dict) and "completed" in data and not isinstance(data["completed"], bool):
            raise serializers.ValidationError({"completed": ["must be a boolean"]})
        return super().to_internal_value(data)

    def validate_parent(self, parent):
        if parent is not None and parent.parent_id is not None:
            raise serializers.ValidationError("a subtask cannot have subtasks")
        return parent

    def validate(self, attrs):
        # Don't let a task that already has subtasks become a subtask itself.
        if self.instance is not None and attrs.get("parent") and self.instance.subtasks.exists():
            raise serializers.ValidationError({"parent": ["a task with subtasks cannot become a subtask"]})
        if self.instance is not None and attrs.get("parent") == self.instance:
            raise serializers.ValidationError({"parent": ["a task cannot be its own parent"]})
        return attrs
