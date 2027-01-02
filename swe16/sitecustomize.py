"""Linux AArch64 collection gate for the selected target, in a clean container."""
import os
if "SWE16_TARGET" in os.environ:
    import ast,ctypes
    _parse=ast.parse
    _gate=ctypes.CDLL('/lab/gate.so').checkpoint
    _target=os.path.abspath(os.environ['SWE16_TARGET'])
    def _capture(source, filename='<unknown>', *args, **kwargs):
        if os.path.abspath(filename)==_target:
            # Parent owns the sole continuation, emulated privately. Never
            # import or run the collected test as a native Python module.
            _gate()
            return _parse(source,filename,*args,**kwargs)
        return _parse(source,filename,*args,**kwargs)
    ast.parse=_capture
