import numpy as np
import pytest
from v15.core import batches, pool, check_batch


def test_causal():
    y=np.arange(20,dtype=np.float32)
    idx,x=next(batches(y,4,3,15))
    assert idx.tolist()==[4,5,6]
    assert x.tolist()==[[0,1,2,3],[1,2,3,4],[2,3,4,5]]
    z=y.copy();z[4:]=1000
    np.testing.assert_array_equal(next(batches(z,4,1,15))[1],x[:1])


def test_batch_invariance():
    x=np.arange(12).reshape(3,4).astype('float32')
    assert check_batch(lambda a:a.mean(1,keepdims=True),x)==1
    with pytest.raises(AssertionError): check_batch(lambda a:np.full((len(a),1),a.mean()),x)


def test_pool():
    x=np.arange(24).reshape(2,3,4)
    np.testing.assert_array_equal(pool(x,'last'),x[:,-1,:])
    np.testing.assert_array_equal(pool(x,'mean'),x.mean(1))
    with pytest.raises(ValueError): pool(np.full((1,2,3),np.nan),'mean')


def test_invalid_window():
    with pytest.raises(ValueError): list(batches(np.arange(3),3,1,3))


def test_holdout_excluded():
    idx=np.concatenate([i for i,_ in batches(np.arange(100),16,7,50)])
    assert idx.min()==16 and idx.max()==49 and len(idx)==34
