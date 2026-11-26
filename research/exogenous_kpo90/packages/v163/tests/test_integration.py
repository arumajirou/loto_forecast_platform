import numpy as np
import pandas as pd
import pytest
from v16.integrate import align_hybrid,validate_vectors,legacy_groups
from v16.search import nested

def test_hybrid():
 d=pd.date_range('2020-01-01',periods=4); y=np.arange(4); f=pd.DataFrame({'loto':'numbers3','unique_id':'N1','ds':d,'y':y,'x':y})
 x,n=align_hybrid(f,'numbers3',1,d,y,['x']); assert n==4 and np.isnan(x[0,0]);np.testing.assert_array_equal(x[1:,0],y[:-1]);f.loc[2,'y']=9
 with pytest.raises(ValueError):align_hybrid(f,'numbers3',1,d,y,['x'])
def test_vector():
 d=pd.date_range('2020-01-01',periods=70);draw=np.arange(1,71);f=pd.DataFrame({'game':['numbers3'],'unique_id':['N1'],'ds':[d[64]],'draw_no':[65],'origin_ds':[d[63]],'origin_draw_no':[64],'vector':[np.ones(3)]});i,z=validate_vectors(f,d,draw,'numbers3',1,3);assert i[0]==64 and z.shape==(1,3);f.loc[0,'origin_draw_no']=65
 with pytest.raises(ValueError):validate_vectors(f,d,draw,'numbers3',1,3)
def test_groups():
 assert sum(map(len,legacy_groups(['w32__a','w32__b','math_w32__x','feat_x']).values()))==4
def test_nested(tmp_path):
 rng=np.random.default_rng(42); y=rng.integers(0,10,340);g={'a':rng.normal(size=(340,4)),'b':rng.normal(size=(340,5))};r,p=nested(g,y,0,9,1,2,5,42,'sqlite:///'+str(tmp_path/'o.db'),'test');assert len(p)==10 and len(r)==2
