from datetime import date

from django.db import transaction
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.response import Response

from .ai import break_down_task, parse_task_text
from .errors import error_response, serializer_errors_to_details, validation_response
from .idempotency import run_idempotent
from .models import Task
from .serializers import TaskSerializer


class TaskViewSet(viewsets.ModelViewSet):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["completed", "priority"]
    search_fields = ["title", "description"]
    ordering_fields = ["created_at", "updated_at", "due_date", "priority", "title"]
    ordering = ["-created_at"]

    # ---- helpers ---------------------------------------------------------
    def _find(self, pk):
        try:
            return Task.objects.get(pk=pk)
        except (Task.DoesNotExist, ValueError, TypeError):
            return None

    @staticmethod
    def _not_found():
        return error_response("NOT_FOUND", "Task not found", [{"field": "id", "issue": "no task with this id"}], 404)

    @staticmethod
    def _subtask_of_subtask():
        return error_response(
            "INVALID_OPERATION",
            "A subtask cannot have subtasks",
            [{"field": "id", "issue": "this task is itself a subtask"}],
            400,
        )

    # ---- CRUD ------------------------------------------------------------
    def create(self, request, *args, **kwargs):
        return run_idempotent(request, lambda: self._create(request))

    def _create(self, request):
        serializer = TaskSerializer(data=request.data)
        if not serializer.is_valid():
            return validation_response(serializer)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def retrieve(self, request, *args, **kwargs):
        task = self._find(kwargs["pk"])
        if task is None:
            return self._not_found()
        return Response(TaskSerializer(task).data)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        task = self._find(kwargs["pk"])
        if task is None:
            return self._not_found()
        serializer = TaskSerializer(task, data=request.data, partial=partial)
        if not serializer.is_valid():
            return validation_response(serializer)
        serializer.save()
        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        task = self._find(kwargs["pk"])
        if task is None:
            return self._not_found()
        task.delete()  # on_delete=CASCADE removes subtasks
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ---- natural language -----------------------------------------------
    @action(detail=False, methods=["post"], url_path="from-text")
    def from_text(self, request):
        return run_idempotent(request, lambda: self._from_text(request))

    def _from_text(self, request):
        body = request.data
        text = body.get("text") if isinstance(body, dict) else None
        if not isinstance(text, str) or not text.strip():
            return error_response(
                "VALIDATION_ERROR", "Validation failed",
                [{"field": "text", "issue": "must be a non-empty string"}], 400,
            )
        try:
            parsed = parse_task_text(text, date.today())
        except Exception:
            return error_response("PARSER_ERROR", "Could not parse task text", [], 502)
        if not isinstance(parsed, dict):
            return error_response("PARSER_ERROR", "Parser returned an invalid result", [], 502)

        data = {k: parsed.get(k) for k in ("title", "description", "due_date")}
        if isinstance(data["due_date"], date):
            data["due_date"] = data["due_date"].isoformat()
        if data["due_date"] is None:
            del data["due_date"]

        # "Never trust the output": validate parser output like user input.
        serializer = TaskSerializer(data=data)
        if not serializer.is_valid():
            return error_response(
                "AI_OUTPUT_INVALID", "Parser output failed validation",
                serializer_errors_to_details(serializer.errors), 502,
            )
        serializer.save()
        payload = dict(serializer.data)
        payload["recurrence"] = parsed.get("recurrence")
        return Response(payload, status=status.HTTP_201_CREATED)

    # ---- subtasks --------------------------------------------------------
    @action(detail=True, methods=["get", "post"], url_path="subtasks")
    def subtasks(self, request, pk=None):
        task = self._find(pk)
        if task is None:
            return self._not_found()
        if request.method == "GET":
            return Response(TaskSerializer(task.subtasks.order_by("created_at"), many=True).data)

        if task.parent_id is not None:
            return self._subtask_of_subtask()
        if not isinstance(request.data, dict):
            return error_response("VALIDATION_ERROR", "Validation failed",
                                  [{"field": "non_field_errors", "issue": "expected a JSON object"}], 400)
        data = request.data.copy()
        data["parent"] = task.pk
        serializer = TaskSerializer(data=data)
        if not serializer.is_valid():
            return validation_response(serializer)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="breakdown")
    def breakdown(self, request, pk=None):
        return run_idempotent(request, lambda: self._breakdown(pk))

    def _breakdown(self, pk):
        task = self._find(pk)
        if task is None:
            return self._not_found()
        if task.parent_id is not None:
            return self._subtask_of_subtask()
        try:
            items = break_down_task(task)
        except Exception:
            return error_response("BREAKDOWN_ERROR", "Could not break down task", [], 502)
        if not isinstance(items, list) or not items:
            return error_response("BREAKDOWN_ERROR", "Breakdown returned no subtasks", [], 502)

        valid, details = [], []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                details.append({"field": f"[{i}]", "issue": "must be an object"})
                continue
            serializer = TaskSerializer(data={**item, "parent": task.pk})
            if serializer.is_valid():
                valid.append(serializer)
            else:
                for d in serializer_errors_to_details(serializer.errors):
                    details.append({"field": f"[{i}].{d['field']}", "issue": d["issue"]})
        if details:  # all-or-nothing: save none
            return error_response("AI_OUTPUT_INVALID", "Breakdown output failed validation", details, 502)

        with transaction.atomic():
            created = [s.save() for s in valid]
        return Response(TaskSerializer(created, many=True).data, status=status.HTTP_201_CREATED)

    # ---- priority --------------------------------------------------------
    @action(detail=False, methods=["get"], url_path=r"priority/(?P<level>[^/.]+)")
    def priority(self, request, level=None):
        if level not in Task.PRIORITIES:
            return error_response(
                "VALIDATION_ERROR", "Validation failed",
                [{"field": "level", "issue": "must be one of low, medium, high"}], 400,
            )
        queryset = self.filter_queryset(self.get_queryset().filter(priority=level))
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(TaskSerializer(page, many=True).data)
