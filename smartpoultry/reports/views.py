import csv
from datetime import timedelta

from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from .models import Report
from .serializers import ReportSerializer


class ReportViewSet(viewsets.ModelViewSet):
    """ViewSet for managing reports."""
    serializer_class = ReportSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Report.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

    @action(detail=False, methods=['post'])
    def generate(self, request):
        """Generate a report using an explicit monthly range or the farm's calendar."""
        period = request.data.get('report_type')
        if period not in ('daily', 'weekly', 'monthly', 'annual'):
            return Response({'report_type': 'Choose Daily, Weekly, Monthly or Annual.'},
                            status=status.HTTP_400_BAD_REQUEST)
        today = timezone.localdate(timezone=timezone.get_default_timezone())
        if period == 'weekly':
            start = today - timedelta(days=6)
        elif period == 'monthly':
            start = today.replace(day=1)
        elif period == 'annual':
            start = today.replace(month=1, day=1)
        else:
            start = today
        end = today
        if period == 'monthly' and ('start_date' in request.data or 'end_date' in request.data):
            start = request.data.get('start_date')
            end = request.data.get('end_date')
        serializer = self.get_serializer(data={
            'report_type': period, 'title': f'{period.title()} Report',
            'start_date': start, 'end_date': end, 'summary': 'Auto-generated report',
            'branch': request.data.get('branch', ''),
        })
        serializer.is_valid(raise_exception=True)
        end = serializer.validated_data['end_date']
        serializer.save(user=request.user, title=f'{period.title()} Report - {end:%m/%d/%Y}')
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=False,methods=['get'],url_path='branch-expenses')
    def branch_expenses(self,request):
        from .branch_analysis import expense_report
        report,rows=expense_report(request)
        if request.query_params.get('export')!='csv': return Response(report)
        response=HttpResponse(content_type='text/csv')
        response['Content-Disposition']='attachment; filename="branch-expenses.csv"'
        writer=csv.writer(response)
        writer.writerow(['Financial date','Branch','Expense type','Description','Amount','Distribution date'])
        def safe(value):
            text=str(value or '')
            return "'"+text if text.lstrip().startswith(('=','+','-','@')) else text
        for row in rows:
            writer.writerow([row.date,safe(row.branch.name if row.branch else 'Unassigned'),row.expense_type,safe(row.description),row.amount,row.inventory_distribution.date if row.inventory_distribution_id else ''])
        return response

    @action(detail=False,methods=['get'],url_path='feed-usage')
    def feed_usage(self,request):
        from .branch_analysis import feed_report
        return Response(feed_report(request))

    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        """Download this report as a formatted Excel workbook with only the owner's records."""
        from .excel_export import build_report_workbook
        report = self.get_object()
        response = HttpResponse(
            build_report_workbook(report),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        filename = f"{report.report_type}_report_{report.start_date}_to_{report.end_date}.xlsx"
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    @action(detail=True, methods=['get'], url_path='download-pdf')
    def download_pdf(self, request, pk=None):
        from .pdf_export import build_report_pdf

        report = self.get_object()
        response = HttpResponse(build_report_pdf(report), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{report.report_type}_report_{report.start_date}_to_{report.end_date}.pdf"'
        return response
