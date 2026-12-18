"""Throwaway: faiss and torch in one process on a Mac, with Row-Bot's own calls. Never merged."""
import os, pathlib, subprocess, sys, sysconfig
MEM = ("import faiss, numpy as np\nx=np.random.rand(%d,1024).astype('float32'); faiss.normalize_L2(x); i=faiss.IndexFlatIP(1024); i.add(x)\n"
       "i.search(x[:1],5); print('faiss memory search, %d rows')")
SMALL, BIG = MEM % (300, 300), MEM % (30000, 30000)
EMB = ("import torch, sentence_transformers\nl=torch.nn.TransformerEncoderLayer(384,6,1536,batch_first=True).eval()\n"
       "with torch.inference_mode(): l(torch.rand(8,128,384))\nprint('torch embeds')")
FW = "import faster_whisper; print('faster_whisper imported')"
WAV = ("import av, io, numpy as np\nb=io.BytesIO(); c=av.open(b,'w',format='wav'); s=c.add_stream('pcm_s16le',rate=16000)\n"
       "f=av.AudioFrame.from_ndarray(np.zeros((1,16000),dtype='int16'),layout='mono'); f.sample_rate=16000\n"
       "[c.mux(p) for p in s.encode(f)]; [c.mux(p) for p in s.encode(None)]; c.close(); b.seek(0)\n"
       "print('av decoded', sum(x.samples for x in av.open(b).decode(audio=0)))")
CV = ("import cv2, numpy as np, tempfile, os\np=os.path.join(tempfile.mkdtemp(),'a.avi'); w=cv2.VideoWriter(p,cv2.VideoWriter_fourcc(*'MJPG'),10,(64,64))\n"
      "[w.write(np.full((64,64,3),n*9,dtype='uint8')) for n in range(20)]; w.release(); r=cv2.VideoCapture(p); print('cv2 read', r.read()[0])")
CASES = {
    "local embeddings: embed, small search": [EMB, SMALL], "local embeddings: embed, big search": [EMB, BIG],
    "local, index build: import faiss, embed, search": ["import faiss", EMB, SMALL],
    "cloud embeddings: small search, then whisper": [SMALL, FW], "whisper, then small search": [FW, SMALL],
    "search, embed, search, embed": [SMALL, EMB, SMALL, EMB],
    "av decode, cv2 decode": [WAV, CV], "cv2 decode, av decode": [CV, WAV], "av, cv2, whisper, av": [WAV, CV, FW, WAV],
}
def show(title):
    print(f"DIAG ==== {title}", flush=True)
    for name, steps in CASES.items():
        try:
            run = subprocess.run([sys.executable, "-X", "faulthandler", "-c", "\n".join(steps)], capture_output=True, text=True, timeout=90)
            code, out, err = run.returncode, run.stdout, run.stderr
        except subprocess.TimeoutExpired:
            code, out, err = "HANGS", "", ""
        print(f"DIAG {name}: exit {code} | {' ; '.join(out.split(chr(10))).strip()}", flush=True)
        if code:
            print("DIAG   stderr:", [x[:160] for x in err.split("\n") if x.startswith(("OMP: Error", "Fatal", "  File"))][:6], flush=True)
show("as installed")
if sys.platform != "darwin":
    sys.exit(0)
site = pathlib.Path(sysconfig.get_paths()["purelib"])
torch, faiss, sk = site / "torch/lib/libomp.dylib", site / "faiss/.dylibs/libomp.dylib", site / "sklearn/.dylibs/libomp.dylib"
for lib in (torch, faiss, sk, site / "faiss/libfaiss.dylib", site / "torch/lib/libtorch_cpu.dylib"):
    print("DIAG", lib.relative_to(site), subprocess.run(f"otool -L '{lib}' | grep -i omp; strings '{lib}' | grep -iE 'LLVM OMP version|clang version' | head -3; vtool -show-build '{lib}' | grep minos",
          shell=True, capture_output=True, text=True).stdout.replace("\n", " | "), flush=True)
kept = {lib: lib.read_bytes() for lib in (faiss, sk)}
for lib in (faiss, sk):
    lib.unlink(); lib.symlink_to(os.path.relpath(torch, lib.parent))
show("faiss and sklearn use torch's libomp (links)")
print("DIAG", subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/subsystem/knowledge_graph", "-x", "-n", "3", "-m", "not slow"], capture_output=True, text=True).stdout[-300:], flush=True)
for lib, data in kept.items():
    lib.unlink(); lib.write_bytes(data)
