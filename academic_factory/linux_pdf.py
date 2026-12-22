"""Export DOCX with an isolated LibreOffice instance on Linux."""
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


def export_pdf_linux(docx, pdf):
    executable = shutil.which("libreoffice") or shutil.which("soffice")
    if not executable:
        raise ValueError("Для экспорта PDF в Linux установите LibreOffice Writer")
    docx, pdf = Path(docx).resolve(), Path(pdf).resolve()
    with TemporaryDirectory(prefix="factory-office-") as temporary:
        work = Path(temporary)
        profile = (work / "profile").as_uri()
        output = work / "output"
        output.mkdir()
        result = subprocess.run(
            [executable, "-env:UserInstallation=" + profile, "--headless",
             "--convert-to", "pdf:writer_pdf_Export", "--outdir", str(output), str(docx)],
            timeout=90, capture_output=True)
        generated = output / (docx.stem + ".pdf")
        if result.returncode or not generated.is_file():
            details = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
            raise ValueError("LibreOffice не создал PDF. " + details)
        with generated.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                raise ValueError("LibreOffice вернул некорректный PDF")
        shutil.copyfile(generated, pdf)
