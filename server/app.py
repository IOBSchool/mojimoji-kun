# もじもじくん 裏方サーバー：FB/インスタのリンクから音声だけを取り出して返す
import os, tempfile, glob, shutil, wave
import av
from flask import Flask, request, send_file, jsonify, after_this_request
import time
import yt_dlp
try:
    from yt_dlp.networking.impersonate import ImpersonateTarget
    IMP = [ImpersonateTarget.from_str("safari-18.4:ios-18.4"), ImpersonateTarget.from_str("chrome")]
except Exception:
    IMP = []

app = Flask(__name__)
TOKEN = os.environ.get("TOKEN", "")


@app.after_request
def cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


def to_wav(src, dst):
    """どんな音声・動画でも、iPhoneが必ず開ける形（16kHzモノラルのWAV）に変える"""
    with av.open(src) as inp, wave.open(dst, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)

        def write(frames):
            for f in frames:
                out.writeframes(bytes(f.planes[0])[: f.samples * 2])

        total = 0
        for frame in inp.decode(audio=0):
            total += frame.samples / frame.sample_rate
            write(resampler.resample(frame))
            if total > 610:  # 画面側の上限は10分。それ以上は変換しない
                break
        write(resampler.resample(None))
        if total == 0:
            raise ValueError("音が入っていません")


@app.get("/")
def health():
    # 音の変換がこのサーバーで本当に動くかを、短い無音で確かめる
    with tempfile.TemporaryDirectory() as d:
        try:
            a, b = os.path.join(d, "a.wav"), os.path.join(d, "b.wav")
            with wave.open(a, "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(44100)
                w.writeframes(b"\x00" * 17640)
            to_wav(a, b)
            return "mojimoji ok 4 wav imp%d" % len(IMP)
        except Exception as e:
            return "mojimoji ok 4 convert-ng " + type(e).__name__


@app.get("/audio")
def audio():
    if not TOKEN or request.args.get("token") != TOKEN:
        return jsonify(error="合言葉がちがいます"), 403
    url = request.args.get("url", "")
    if not url.startswith("http"):
        return jsonify(error="リンクが正しくありません"), 400
    tmp = tempfile.mkdtemp()

    @after_this_request
    def cleanup(resp):
        shutil.rmtree(tmp, ignore_errors=True)  # 送信中のファイルは開いたままなので消してよい
        return resp

    error = "音声を取り出せませんでした"
    # インスタが「回数が多すぎる(429)」で断ったら、スマホやパソコンのブラウザのふりをして取り直す
    tries = [None] + IMP
    n = 0
    for imp in tries:
        limited = False
        # 小さい動画を先に試し、だめなら音声だけのファイルを試す
        for fmt in ["w[ext=mp4]/b[ext=mp4]", "ba[ext=m4a]/ba/b"]:
            n += 1
            opts = {
                "format": fmt,
                "outtmpl": os.path.join(tmp, "a%d.%%(ext)s" % n),
                "quiet": True,
                "noplaylist": True,
                "max_filesize": 100 * 1024 * 1024,
            }
            if imp is not None:
                opts["impersonate"] = imp
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
                files = glob.glob(os.path.join(tmp, "a%d.*" % n))
                if not files:
                    continue
                wav = os.path.join(tmp, "out%d.wav" % n)
                to_wav(files[0], wav)
                return send_file(wav, mimetype="audio/wav")
            except Exception as e:
                msg = str(e)
                error = "音声を取り出せませんでした：" + msg[:200]
                if "429" in msg or "Too Many" in msg:
                    limited = True
                    break  # 形式を変えても同じなので、取り方を変える
        if not limited:
            break
        time.sleep(2)
    if "429" in error or "Too Many" in error:
        error = "LIMIT:" + error
    return jsonify(error=error), 502
