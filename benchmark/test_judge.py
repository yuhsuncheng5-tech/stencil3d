import tempfile, pathlib, numpy as np
from judge import compare
with tempfile.TemporaryDirectory() as d:
    r=pathlib.Path(d)/'ref'; o=pathlib.Path(d)/'out'
    np.array([.25,.5,.75],dtype='<f8').tofile(r)
    for values,expected in [([.25,.5,.75],'AC'),([.25,.6,.75],'WA'),([.25,np.nan,.75],'WA'),([.25,.5],'WA')]:
        np.array(values,dtype='<f4').tofile(o)
        assert compare(r,o,3)['status']==expected
    print('4/4 judge checks passed')
