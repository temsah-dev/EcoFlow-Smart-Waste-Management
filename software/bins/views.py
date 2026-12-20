from rest_framework import status
from rest_framework.permissions import IsAdminUser, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Bin
from .serializers import BinSerializer


class BinListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAdminUser()]
        return [IsAuthenticatedOrReadOnly()]

    def get(self, request):
        bins = Bin.objects.all().order_by("id")
        return Response(BinSerializer(bins, many=True).data)

    def post(self, request):
        serializer = BinSerializer(data=request.data)
        if serializer.is_valid():
            bin_obj = serializer.save()
            return Response(BinSerializer(bin_obj).data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class BinDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method in ("PATCH", "PUT", "DELETE"):
            return [IsAdminUser()]
        return [IsAuthenticatedOrReadOnly()]

    def get(self, request, pk):
        try:
            bin_obj = Bin.objects.get(pk=pk)
        except Bin.DoesNotExist:
            return Response({"error": "Bin not found"}, status=status.HTTP_404_NOT_FOUND)
        return Response(BinSerializer(bin_obj).data)

    def patch(self, request, pk):
        try:
            bin_obj = Bin.objects.get(pk=pk)
        except Bin.DoesNotExist:
            return Response({"error": "Bin not found"}, status=status.HTTP_404_NOT_FOUND)
        serializer = BinSerializer(bin_obj, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
