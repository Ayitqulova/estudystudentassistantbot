"""eStudy'ga fayl yuklash (standart Moodle 4 oqimi).

Tuzilma 2026-10-28 da REAL eStudy'da (topshiriq id=304, editsubmission sahifasi) tekshirilgan:
  1) GET  /mod/assign/view.php?id=<cmid>&action=editsubmission
     forma (class=mform, POST view.php): lastmodified, id, userid, action=savesubmission, sesskey,
     _qf__mod_assign_submission_form, files_filemanager=<qoralama itemid>, submitbutton
     fayl tanlagich sozlamalari JS'da: client_id, context id, repositories (type "upload")
  2) POST /repository/repository_ajax.php?action=upload  — fayl QORALAMA maydoniga tushadi
  3) POST forma (submitbutton) — topshiriq saqlanadi
  4) Agar eStudy "qoralama" rejimida bo'lsa (Submit for grading tugmasi) — o'sha haqiqiy forma yuboriladi
Natijani chaqiruvchi (upload_service) topshirish holatini QAYTA O'QIB tasdiqlaydi.

save=False — faqat 1-2 bosqichlar (qoralamaga yuklash): sinov uchun, topshirish o'zgarmaydi.
Parol, sesskey va cookie hech qachon logga yozilmaydi.
"""
import json
import re

from bs4 import BeautifulSoup

from estudy.html_provider import BASE, EstudyClient, EstudyUnavailable


class UploadNotAvailable(Exception):
    """eStudy bu topshiriqqa fayl yuklashga ruxsat bermaydi yoki sahifa kutilgandek emas."""


def _cmid(assign_url: str) -> int:
    m = re.search(r"[?&]id=(\d+)", assign_url)
    if not m:
        raise UploadNotAvailable("Topshiriq manzili noto'g'ri")
    return int(m.group(1))


def _submission_form(html: str):
    """Topshirish formasi: barcha maydonlari bilan. Fayl maydoni bo'lmasa — None."""
    soup = BeautifulSoup(html, "html.parser")
    for form in soup.find_all("form"):
        if not form.select("input[name=files_filemanager]"):
            continue
        fields = {}
        for i in form.find_all("input"):
            name, typ = i.get("name"), (i.get("type") or "").lower()
            if not name or typ in ("submit", "button", "file"):
                continue
            if typ in ("checkbox", "radio") and not i.has_attr("checked"):
                continue
            fields[name] = i.get("value", "")
        submit = form.find("input", {"type": "submit", "name": "submitbutton"})
        if submit:
            fields["submitbutton"] = submit.get("value", "Save changes")
        return fields
    return None


def _picker_settings(html: str) -> dict:
    """Fayl tanlagich sozlamalari (sahifadagi JS'dan): client_id, kontekst, "upload" repository id."""
    client = re.search(r'"client_id":"([0-9a-f]+)"', html)
    ctx = re.search(r'"context":\{"id":(\d+)', html) or re.search(r'"contextid":(\d+)', html)
    # repositories: {"5":{"id":"5","name":"Upload a file","type":"upload",...}}
    repo = re.search(r'"id":"?(\d+)"?,"name":"[^"]*","type":"upload"', html)
    if not (client and ctx and repo):
        raise UploadNotAvailable("Fayl yuklash maydoni sozlamalari topilmadi")
    return {"client_id": client.group(1), "ctx_id": ctx.group(1), "repo_id": repo.group(1)}


def _upload_to_draft(cl: EstudyClient, settings: dict, itemid: str, sesskey: str,
                     file_name: str, content: bytes):
    r = cl._client.post(
        f"{BASE}/repository/repository_ajax.php", params={"action": "upload"},
        data={"sesskey": sesskey, "repo_id": settings["repo_id"], "itemid": itemid,
              "ctx_id": settings["ctx_id"], "client_id": settings["client_id"],
              "savepath": "/", "title": file_name, "author": "", "license": "unknown",
              "overwrite": "1"},
        files={"repo_upload_file": (file_name, content)},
        timeout=120,
    )
    if r.status_code >= 500:
        raise EstudyUnavailable(f"Fayl yuklash: HTTP {r.status_code}")
    try:
        data = r.json()
    except json.JSONDecodeError:
        raise UploadNotAvailable("eStudy fayl yuklash javobini tushunib bo'lmadi")
    if isinstance(data, dict) and data.get("error"):
        raise UploadNotAvailable(f"eStudy faylni qabul qilmadi: {data['error']}")
    return data


def _finish_draft_submission(cl: EstudyClient, cmid: int, html: str):
    """eStudy "qoralama" rejimida bo'lsa: view sahifasidagi haqiqiy "Submit" formasini, so'ng
    tasdiqlash sahifasidagi formani yuboradi. Bunday forma bo'lmasa — hech narsa qilmaydi."""
    soup = BeautifulSoup(html, "html.parser")
    for form in soup.find_all("form"):
        hidden = {i.get("name"): i.get("value", "") for i in form.find_all("input") if i.get("name")}
        if hidden.get("action") != "submit":
            continue
        page = cl._client.get(f"{BASE}/mod/assign/view.php", params={"id": cmid, "action": "submit"}).text
        csoup = BeautifulSoup(page, "html.parser")
        for cform in csoup.find_all("form"):
            fields = {}
            for i in cform.find_all("input"):
                name, typ = i.get("name"), (i.get("type") or "").lower()
                if not name or typ in ("button",):
                    continue
                if typ == "checkbox":  # "Bu mening ishim" kabi tasdiq — foydalanuvchi bot'da tasdiqlagan
                    fields[name] = i.get("value", "1")
                    continue
                if typ == "submit" and name != "submitbutton":
                    continue
                fields[name] = i.get("value", "")
            if fields.get("action") == "confirmsubmission":
                cl._client.post(f"{BASE}/mod/assign/view.php", data=fields)
                return
        raise UploadNotAvailable("Topshirishni tasdiqlash formasi topilmadi")


def remove_submission(login: str, password: str, assign_url: str) -> None:
    """eStudy'dagi topshirishni olib tashlaydi ("Remove submission").
    Tuzilma REAL eStudy'da (id=1832, 2026-10-28) ko'rilgan:
      GET  view.php?id=<cmid>&action=removesubmissionconfirm  — tasdiqlash sahifasi
      POST view.php: id, action=removesubmission, sesskey, userid  ("Continue")
    eStudy ruxsat bermasa (baholangan, muddat tugagan, bloklangan) — forma bo'lmaydi va
    UploadNotAvailable chiqadi. Natijani chaqiruvchi holatni qayta o'qib tekshiradi."""
    cmid = _cmid(assign_url)
    with EstudyClient(login, password) as cl:
        page = cl._client.get(f"{BASE}/mod/assign/view.php",
                              params={"id": cmid, "action": "removesubmissionconfirm"}).text
        for form in BeautifulSoup(page, "html.parser").find_all("form"):
            fields = {i.get("name"): i.get("value", "") for i in form.find_all("input") if i.get("name")}
            if fields.get("action") == "removesubmission" and str(fields.get("id")) == str(cmid):
                r = cl._client.post(f"{BASE}/mod/assign/view.php", data=fields)
                if r.status_code >= 500:
                    raise EstudyUnavailable(f"Bekor qilish: HTTP {r.status_code}")
                return
    raise UploadNotAvailable("eStudy bu topshirishni bekor qilishga ruxsat bermadi "
                             "(baholangan, muddat tugagan yoki o'zgartirish yopilgan bo'lishi mumkin)")


def upload_file(login: str, password: str, assign_url: str, file_name: str, content: bytes,
                save: bool = True) -> str:
    """Faylni topshiriqqa yuklaydi. Muvaffaqiyatda qoralama itemid'ni qaytaradi.
    Xato bo'lsa: UploadNotAvailable (tuzatib bo'lmaydigan) yoki EstudyUnavailable (vaqtinchalik)."""
    cmid = _cmid(assign_url)
    with EstudyClient(login, password) as cl:
        page = cl._client.get(f"{BASE}/mod/assign/view.php",
                              params={"id": cmid, "action": "editsubmission"}).text
        fields = _submission_form(page)
        if not fields:
            raise UploadNotAvailable("Bu topshiriqqa eStudy'da fayl yuklab bo'lmaydi "
                                     "(muddat tugagan, yopilgan yoki fayl maydoni yo'q)")
        if str(fields.get("id")) != str(cmid) or fields.get("action") != "savesubmission":
            raise UploadNotAvailable("Topshirish formasi boshqa topshiriqqa tegishli")
        settings = _picker_settings(page)
        _upload_to_draft(cl, settings, fields["files_filemanager"], fields["sesskey"], file_name, content)
        if not save:
            return f"draft:{fields['files_filemanager']}"

        r = cl._client.post(f"{BASE}/mod/assign/view.php", data=fields)
        if r.status_code >= 500:
            raise EstudyUnavailable(f"Saqlash: HTTP {r.status_code}")
        if _submission_form(r.text):
            # Muvaffaqiyatda eStudy view sahifasiga qaytaradi; forma qayta chiqsa — saqlanmagan
            raise UploadNotAvailable("eStudy topshiriqni saqlamadi (forma xatosi)")
        view = cl._client.get(f"{BASE}/mod/assign/view.php", params={"id": cmid}).text
        _finish_draft_submission(cl, cmid, view)
        return f"itemid:{fields['files_filemanager']}"
