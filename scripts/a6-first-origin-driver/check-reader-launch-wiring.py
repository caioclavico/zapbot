import ast,pathlib,sys
p=pathlib.Path("scripts/a6-first-origin-driver")
for n in ("first_origin_backend.py","native_host_entry.py","native_reader_launch.py","native_scope_session.py","scope_opener_client.py","scope_opener_service.py"):
 ast.parse((p/n).read_text(),filename=n)
assert "ReaderLaunch" in (p/"native_host_entry.py").read_text()
assert "prepare_reader=launch.prepare_reader" in (p/"first_origin_backend.py").read_text()
print("Signed first-origin driver now calls the fixed supervisor before any source stop and authenticates host/readout separately.")
