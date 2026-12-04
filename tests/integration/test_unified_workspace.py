from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.documents.models import Document
from apps.tenants.models import Branch


def test_branch_management_in_active_business(owner_client, business, other_business):
    url = reverse("workspace:branches:create")
    response = owner_client.post(url, {"code": "HQ", "name": "Main shop", "is_active": "on"})
    assert response.status_code == 302
    branch = Branch.all_objects.get(business=business, code="HQ")
    response = owner_client.get(reverse("workspace:branches:list"))
    assert response.status_code == 200 and b"Main shop" in response.content
    private = Branch.all_objects.create(business=other_business, name="Other shop", code="HQ")
    assert owner_client.get(reverse("workspace:branches:edit", args=[private.pk])).status_code == 404
    assert owner_client.get(reverse("workspace:branches:edit", args=[branch.pk])).status_code == 200


def test_private_document_download(owner_client, other_owner, other_business, monkeypatch, tmp_path):
    monkeypatch.setattr(Document._meta.get_field("file"), "storage", FileSystemStorage(tmp_path))
    response = owner_client.post(reverse("workspace:documents"), {
        "title": "Delivery note", "file": SimpleUploadedFile("note.txt", b"Received"),
    })
    assert response.status_code == 302
    document = Document.objects.get(title="Delivery note")
    url = reverse("workspace:download", args=[document.pk])
    download = owner_client.get(url)
    assert b"".join(download.streaming_content) == b"Received"
    owner_client.force_login(other_owner)
    assert owner_client.get(url).status_code == 404
