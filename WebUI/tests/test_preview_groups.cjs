const assert=require('node:assert/strict');
const groups=require('../../assets/preview-groups.js');
assert.deepEqual(groups(['src','src_loss','dst','dst_loss','pred']),['src','src','dst','dst','dst']);
assert.deepEqual(groups(['src','src_loss','cast','grade','dst','dst_loss','cast','grade','pred']),['src','src','src','src','dst','dst','dst','dst','dst']);
assert.deepEqual(groups(['src','src_loss','dst','merge']),['src','src','dst','dst']);
assert.deepEqual(groups(['src','src_loss','pred']),['src','src','src']);
console.log('Preview grouping: 4 regression cases passed');
