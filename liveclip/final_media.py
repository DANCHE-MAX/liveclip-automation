"""Compare the actual export with reviewed audio, transcript and source frames."""
import hashlib
import math
from pathlib import Path
import subprocess
import imageio_ffmpeg
import numpy as np
from .daily_bundle import media_probe


def _run(args):
    return subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error',*args],capture_output=True,check=True).stdout


def _audio(path):
    return np.frombuffer(_run(['-i',str(path),'-vn','-ac','1','-ar','16000','-f','f32le','pipe:1']),dtype='<f4').astype(np.float64)


def _frame(path, time):
    raw=_run(['-ss',str(max(0,time-1e-5)),'-i',str(path),'-frames:v','1','-vf','scale=64:64,format=rgb24','-f','rawvideo','pipe:1'])
    if len(raw)!=4096*3:raise ValueError('Missing final/source frame evidence')
    return np.frombuffer(raw,dtype=np.uint8).astype(float)


def _frame_times(path):
    import av
    with av.open(str(path)) as container:
        rate=container.streams.video[0].average_rate
        period=1/float(rate) if rate and float(rate)>0 else None
        times=[float(frame.time) for frame in container.decode(video=0) if frame.time is not None]
    if not times or any(b<=a for a,b in zip(times,times[1:])):raise ValueError('Missing/invalid decoded video frame timestamps')
    if period is None:raise ValueError('Unknown decoded video frame rate')
    return times,period


def verify_export(source, final, reviewed_audio, start, end, transcript):
    if not isinstance(transcript,str) or not transcript.strip():raise ValueError('Actual reviewed ASR required')
    if not all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) for x in (start,end)) or not 0<=start<end or end-start>30:
        raise ValueError('Invalid approved final interval')
    for p in (source,final,reviewed_audio):
        if Path(p).is_symlink() or not Path(p).is_file():raise ValueError('Media missing or symlink')
    info=media_probe(Path(final));expected=end-start
    if not info['audio'] or not info['video'] or not 0<info['duration']<=30 or abs(info['duration']-expected)>.3:
        raise ValueError('Export duration/audio/video differs from approved interval')
    # Full decode, then compare the actual AAC export against the exact audio
    # whose ASR and semantic review passed. No additional paid ASR is needed.
    actual=_audio(final);reference=_audio(reviewed_audio)
    if abs(len(reference)/16000-expected)>.1:raise ValueError('Reviewed audio duration differs')
    if len(actual)<len(reference)-480 or len(actual)>len(reference)+1600:raise ValueError('Export audio does not cover the complete reviewed interval')
    n=min(len(actual),len(reference));trim=min(1600,n//10)
    if n<16:raise ValueError('Insufficient audio samples')
    a=actual[trim:n-trim];b=reference[trim:n-trim]
    a=a-a.mean();b=b-b.mean();den=float(np.linalg.norm(a)*np.linalg.norm(b))
    correlation=float(np.dot(a,b)/den) if den>1e-10 else 0
    if correlation<.90:raise ValueError('Export audio differs from reviewed audio')
    windows=[]
    for offset in range(0,n,1600):
        a=actual[offset:min(n,offset+1600)];b=reference[offset:min(n,offset+1600)]
        if len(a)<160:continue
        a=a-a.mean();b=b-b.mean();den=float(np.linalg.norm(a)*np.linalg.norm(b))
        score=float(np.dot(a,b)/den) if den>1e-10 else (1.0 if np.mean(a*a)+np.mean(b*b)<1e-10 else 0.0)
        if score<.85:raise ValueError('Export audio contains a missing/changed reviewed speech interval')
        windows.append(score)
    times=sorted(set([min(.1,expected/4),max(0,expected-min(.1,expected/4)),
                      *[min(i+.5,expected-.01) for i in range(math.ceil(expected))]]))
    # Container duration can extend beyond the last video PTS. Seek at decoded
    # frame presentation times, including the true last frame, rather than a
    # fractional tail where ffmpeg correctly returns no further frame.
    available,period=_frame_times(final)
    if available[0]>max(.1,period) or expected-available[-1]>max(.1,period*1.5):
        raise ValueError('Export video does not cover the complete reviewed interval')
    times=sorted({min(available,key=lambda t:abs(t-target)) for target in times})
    frame_errors=[float(np.mean(np.abs(_frame(final,t)-_frame(source,start+t)))) for t in times]
    if any(x>25 for x in frame_errors):raise ValueError('Export frames differ from approved source interval')
    return {'status':'verified','expected_duration':expected,'actual_duration':info['duration'],
            'duration_error':abs(info['duration']-expected),'audio_correlation':correlation,'audio_window_correlations':windows,
            'source_frame_mean_errors':frame_errors,'frame_offsets':times,
            'reviewed_audio_sha256':hashlib.sha256(Path(reviewed_audio).read_bytes()).hexdigest(),
            'asr_text_sha256':hashlib.sha256(transcript.encode()).hexdigest(),
            'method':'reviewed_asr_audio_and_source_frames_compared_with_export_no_new_model_request'}
