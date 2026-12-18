"""Throwaway: which native libraries end a process on a Mac. Never merged."""
import glob, os, subprocess, sys
FAISS = "import faiss, numpy as np; i=faiss.IndexFlatL2(64); x=np.random.rand(20000,64).astype('float32'); i.add(x); i.search(x[:2000],5); print('faiss used', faiss.omp_get_max_threads())"
TORCH = "import torch; a=torch.rand(1500,1500); (a@a).sum(); torch.nn.functional.softmax(a,0); print('torch used', torch.get_num_threads())"
SK = "import numpy as np; from sklearn.cluster import KMeans; KMeans(8,n_init=1).fit(np.random.rand(20000,16)); print('sklearn used')"
FW = "import faster_whisper; print('faster_whisper imported')"
ORT = "import onnxruntime; print('onnxruntime imported')"
CASES = {
    "faster_whisper alone": [FW], "faiss used, torch imported": [FAISS, "import torch; print('torch imported')"],
    "faiss used, torch used": [FAISS, TORCH], "torch used, faiss used": [TORCH, FAISS],
    "torch imported, faiss used": ["import torch", FAISS], "faiss imported, torch used": ["import faiss", TORCH],
    "faiss used, faster_whisper": [FAISS, FW], "sklearn used, torch used": [SK, TORCH], "torch used, sklearn used": [TORCH, SK],
    "faiss used, sklearn used": [FAISS, SK], "cv2, then av": ["import cv2", "import av; print('av')"], "all": [ORT, FAISS, SK, TORCH, FW],
    "faiss, torch, faiss again": [FAISS, TORCH, FAISS],
    "torch used on a thread after faiss": [FAISS, "import threading; t=threading.Thread(target=lambda: exec(" + repr(TORCH) + ")); t.start(); t.join()"],
}
for name, steps in CASES.items():
    run = subprocess.run([sys.executable, "-X", "faulthandler", "-c", "\n".join(steps)], capture_output=True, text=True, timeout=300)
    print(f"DIAG {name}: exit {run.returncode} | {' ; '.join(run.stdout.split(chr(10))).strip()}", flush=True)
    if run.returncode:
        print("DIAG   stderr:", run.stderr[:1800], flush=True)
if sys.platform != "darwin":
    sys.exit(0)
env = {**os.environ, "ROW_BOT_TEST_MODE": "1"}
run = subprocess.run([sys.executable, "-m", "pytest", "tests", "-s", "-n", "auto", "--dist", "loadfile", "--max-worker-restart=0", "-m",
                      "platform and not slow and not live_provider and not e2e", "-q"], env=env, stdout=open("diag-out.txt", "w"), stderr=subprocess.STDOUT)
text = open("diag-out.txt", errors="replace").read()
print("DIAG suite exit", run.returncode, flush=True)
lines = text.split("\n")
for n, line in enumerate(lines):
    if "OMP" in line or "node down" in line or "DIAGLIB" in line or "Fatal Python" in line or line.startswith("FAILED"):
        print("DIAG |", line[:400]); [print("DIAG >", x[:200]) for x in lines[n + 1:n + (40 if "Fatal" in line else 3)]]
for path in glob.glob("/private/var/folders/**/fatal*.log", recursive=True, include_hidden=True) + glob.glob(".tmp/**/*fatal*", recursive=True, include_hidden=True):
    try:
        body = open(path, errors="replace").read()
    except OSError:
        continue
    if "Fatal" in body:
        print("DIAG file", path); print(body[:6000])
for path in glob.glob(os.path.expanduser("~/Library/Logs/DiagnosticReports/*.ips")):
    body = open(path, errors="replace").read()
    print("DIAG report", path, len(body))
    i = body.find('"termination"'); print(body[i:i + 400]); i = body.find('"faultingThread"'); print(body[i:i + 2500])
