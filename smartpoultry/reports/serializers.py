from django.utils import timezone
from rest_framework import serializers
from core.input_rules import is_record_id
from core.models import Branch
from .models import Report


class ReportSerializer(serializers.ModelSerializer):
    branch = serializers.CharField(source='branch_filter', required=False, allow_blank=True, max_length=18)

    def validate(self, attrs):
        start = attrs.get('start_date', getattr(self.instance, 'start_date', None))
        end = attrs.get('end_date', getattr(self.instance, 'end_date', None))
        if start and end and end < start:
            raise serializers.ValidationError({'end_date': 'End date must be on or after the start date.'})
        today = timezone.localdate()
        for field in ('start_date', 'end_date'):
            value = attrs.get(field)
            if value and value != getattr(self.instance, field, None) and value > today:
                raise serializers.ValidationError({field: 'Report dates cannot be in the future.'})
        branch_filter = attrs.get('branch_filter')
        if branch_filter is not None:
            if branch_filter in ('', 'unassigned'):
                attrs['branch_label'] = 'Unassigned farm costs' if branch_filter else ''
            else:
                owner = self.context['request'].user
                branch = Branch.objects.filter(pk=branch_filter, farm__owner=owner).first() if is_record_id(branch_filter) else None
                if branch is None:
                    raise serializers.ValidationError({'branch': 'Select a branch from your farm.'})
                attrs.update(branch_filter=str(branch.pk), branch_label=branch.name)
        return attrs

    class Meta:
        model = Report
        fields = ['id', 'report_type', 'title', 'start_date', 'end_date', 'branch', 'branch_label',
                  'summary', 'generated_at', 'updated_at']
        read_only_fields = ['id', 'branch_label', 'generated_at', 'updated_at']
