"""Verify a saved MXF's SPS and strict decode; does not establish source precision."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import av
import imageio_ffmpeg

from fs5_mxf_headers import read_xavc


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('clip',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--origin',required=True,choices=['physical-stock','physical-candidate','emulator'])
    args=parser.parse_args()
    if args.output.exists(): parser.error('choose a new output')
    digest=hashlib.sha256(args.clip.read_bytes()).hexdigest()
    sps=read_xavc(args.clip)
    assert sps is not None,'No AVC SPS found'
    command=[imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-xerror','-err_detect','explode',
             '-threads','2','-i',str(args.clip),'-map','0:v:0','-map','0:a?','-f','null','-']
    decoded=subprocess.run(command,capture_output=True,timeout=180)
    report=dict(kind='saved-fs5-clip-sps-and-decode-verification',origin=args.origin,
        clip_sha256=digest,bytes=args.clip.stat().st_size,
        avc_sps=sps,strict_ffmpeg_returncode=decoded.returncode,
        strict_decode_includes_audio=True,stderr_bytes=len(decoded.stderr),
        passed=False)
    try:
        assert decoded.returncode==0 and not decoded.stderr,'Strict decode failed'
        with av.open(str(args.clip)) as container:
            stream=container.streams.video[0]; context=stream.codec_context
            report['stream']=dict(codec=context.name,profile=context.profile,width=context.width,
                height=context.height,pixel_format=context.format.name,average_rate=str(stream.average_rate),
                time_base=str(stream.time_base),stream_duration=stream.duration,
                audio_streams=len(container.streams.audio))
            frames=0; first=last=None; formats=set()
            for frame in container.decode(stream):
                assert (frame.width,frame.height)==(sps['width'],sps['height'])
                if last is not None and frame.pts is not None and last['pts'] is not None:
                    assert frame.pts>last['pts'],'Non-increasing decoded presentation time'
                row=dict(pts=frame.pts,width=frame.width,height=frame.height,
                         format=frame.format.name,key_frame=bool(frame.key_frame))
                formats.add(frame.format.name)
                if first is None: first=row
                last=row; frames+=1
        assert frames>0,'No decoded frames'
        report.update(decoded_frames=frames,first_frame=first,last_frame=last,
                      frame_formats=sorted(formats),passed=True)
    finally:
        report['limitations']=[
            'Origin is supplied by the caller; capture provenance must be established separately.',
            'Successful decode and10bit metadata alone do not prove10bit source precision or a working firmware patch.',
            'No host re-encoding is performed.']
        with args.output.open('x') as stream: json.dump(report,stream,indent=2)
    print(json.dumps({k:report[k] for k in ('passed','clip_sha256','decoded_frames','frame_formats','avc_sps')}))


if __name__=='__main__': main()
