# V8.5 stage A4: test and sanitizer evidence manifest

**Final candidate `0a26226`:** results in the [closure report](V85_A4_CLOSURE_REPORT.md#6-verification), raw files in the evidence store under `x/`. Everything below is history.

## Candidate

| Item | Value |
|---|---|
| Code commit | `562561aa36a3847ae46057ae4778a96fc297bd47` |
| Tree | `b58fe479449a3935bffaf5088e16f7cb2f510a0a` |
| `native/` tree | `4afde348ad58dbfcdbf8deaef31d07a36823e8d5` |
| `pi/` tree, unchanged by A4 | `ca5f1deba0337cef95945fea21ada6a8575b079c` (A3 `5de54c5`: `ca5f1deba0337cef95945fea21ada6a8575b079c`) |
| Base (A3 documents) | `7d1964f` |

The commit that adds this file changes documentation only.

## Local verification run 3 (`a4/verify-3/`, on the code commit)

The code commit changes one test in `tests/test_capture_engines.py` from `04e7eba` (A4-T1). Native sources, the
planted-defect tools and the sanitizer inputs are identical, so run 2's defect and sanitizer results apply unchanged.
Run 3 repeats the full suite: **1,421 tests in 126 modules, 0 failures, 0 errors, 0 skips** (504 + 221 + 181 + 164 +
181 + 170). The corrected test passed 3 times in a row in all 7 engine variants, and `tests.test_capture_engines`
passed as a whole (319 tests). No planted defect is detected through this test: the byte-limit defects are caught by
the native check program.

## Local verification run 2 (`a4/verify-2/`, `scripts/a4_verify.sh 2`, on `04e7eba`)

Machine load before: 0.54; after: 2.69 (the run itself). Nothing else ran.

| Step | Result | Executed | Skipped | Duration |
|---|---|---|---|---|
| Engine planted defects (`tools/capture_engine_checks.py`) | **77 of 77 detected**, 0 missed, including the 3 A4 defects | 77 | 0 | 713 s |
| Runtime planted defects | **32 of 32 detected**; unchanged control passes | 32 + control | 0 | 347 s |
| Serial planted defects | **30 of 30 detected**; unchanged control passes | 30 + control | 0 | 288 s |
| Runtime sanitizers (ASan with UBSan, and TSan: program, check, consumer, allocation, serial, serial differential, tests) | Pass; 60 rounds; address, undefined and thread controls reported | all | 0 | 339 s |
| Engine sanitizers, ASan/UBSan | Program and contract pass (169 contract tests); planted heap-use-after-free reported | all | 0 | 257 s (both) |
| Engine sanitizers, TSan | Program and contract pass (169); 2 of 2 planted data races reported | all | 0 | (above) |
| ruff | All checks passed | — | — | — |
| pyright | 0 errors, 0 warnings | — | — | — |
| Full suite, 6 shards | **1,421 tests, 0 failures, 0 errors, 0 skips** (504 + 221 + 181 + 164 + 181 + 170) | 1,421 | 0 | about 4 min (parallel shards) |

No skipped, unsupported or unexecuted test is counted as a pass: every shard log ends in `OK` with no
`skipped=` or `expected failures=` count, and every planted-defect set reports each defect individually.

The A4 planted defects and where they fail:

| Defect | Failing check |
|---|---|
| A4: co-located notify dropped | `capture_engine_check.cpp:827` (writer not woken before the limit) |
| A4: writer keeps its placement under another policy | `capture_engine_check.cpp:856` (`CPU_EQUAL` of mask and starting set) |
| A4: partial batch not woken at its budget | `capture_engine_check.cpp:738` (record not taken before the limit) |

## Earlier runs (kept)

- `a4/verify-1/` on `053be7c`: engine defects stopped at 18 detected on two stale defect texts; gate 1 failure (the
  header test counted 18 codes against 17). Both were fixed in `04e7eba`, then verification run 2 ran in full.
- `a4/checks/`: first runs of the A4 defects (3 of 3) and engine sanitizers on `053be7c`. One contract test failed
  there (policy 3 had become valid) and was corrected in the same commit before run 2.
- `a4/campaign/harness-error-1/`: a campaign launch that failed on every run with a harness error. No measurements.

## Hosted CI

Recorded in the [final gate decision](V85_A4_FINAL_GATE_DECISION.md) with run identifiers and job counts. Hosted
results are exploratory. Software qualification run 51048466106 on `04e7eba` **failed**: one inherited test,
`NativeBatchEngineTests.test_concurrent_producers_past_the_byte_limit_end_the_capture`, ended with `file_limit`
instead of `byte_limit`. The other 1,420 tests passed. The hosted writer kept up with four producers for 20 seconds
(497,265 records, byte high water 3,780 of 4,096), so the pending-byte limit was never reached. The test is unchanged
since A0, and A4 does not change the `batch` path. The corrected test stalls the writer on a full pipe, as its
queue-limit sibling does. Log: `a4/hosted/51048466106/failed.txt`.

## Scripts

| File | Bytes | SHA-256 |
|---|---|---|
| `scripts/a4_verify.sh` | 1,668 | `c45256b6b98e6f41726d1ef302d1b23323e6005c9e1b2a9f04bfa422b2751f7d` |
| `scripts/a4_campaign.py` | 3,794 | `3fbca85b13546ec201d2d341b6b9fdf6d82c603f765cc88ad0501329af0c71aa` |
| `scripts/a4_campaign_eval.py` | 3,088 | `43ccf567ba5c8fc1d5c9c7cb0b3550bea3b5e1bf93defc6319636a2a1c4dcaef` |
| `scripts/a4_p1.py` | 1,439 | `94564911985633a09fc5da0536134b7f43db3618b5e757b22ab16e34c0218de7` |
| `scripts/a4_wakes.py` | 3,122 | `a6c6cf79f27e9e28b571593783d03f01972945c467981fb156b00af3d0c6fc26` |
| `scripts/a4_wakes_table.py` | 1,283 | `54cba5d074eecb7a8b6441e9dae6ce3b62b47062b09d0475ca5f115a650e6387` |
| `scripts/a4_rss.py` | 2,233 | `f6a9d24e9361e5c38b35a8c82cd051e17a2620e9ca8c1a2d5bd1b4e040b7932a` |
| `scripts/a4_d18.sh` | 1,994 | `3d51adcf056df76ac060ed22589ee464b0e884df473076018e98bf66d4f053b4` |
| `scripts/a4_d18_run.sh` | 506 | `2104373a89ca6b4d42abbfb8bf275eb0f5875e5264ac8e9925e33389a4dcf801` |
| `scripts/d18_evaluate.py` | 1,890 | `c87f9332006fce9f2e244a3863fb3e9e07a5af6048f9c5051de5a2f0a124660a` |
| `scripts/a4_manifest.py` | 2,111 | `13b9d68b65cd1c39094be40d8c7212d54c7de7ecc3bd128ee75fec0afebed29c` |

## Evidence files

184 files, relative to the campaign evidence store outside the repository. Compiled programs, capture files and exported sources are kept there but not listed.

| File | Bytes | SHA-256 |
|---|---|---|
| `a4/PREDECLARED_RULES.md` | 2,088 | `f1e983f89155c834d1079349a6faf2099c0bfe2fc352c6a261073b73b03f6681` |
| `a4/ablate-pilot.out` | 1,613 | `22a4caf4c7697ecacc670953956c44f0dcaf25e89eb92ec3280b4d992e5334eb` |
| `a4/ablate-pilot2.out` | 1,431 | `6eeb21aa80989f0df2bb4671942f4827710194e84b648ba4f87cd5bf2f4b2fab` |
| `a4/ablation/pilot-after.txt` | 26 | `99d1221ee9a7ada7359064faa620f703add73b5318b9456ac81e24909141f273` |
| `a4/ablation/pilot-before.txt` | 25 | `1ba632d10e25e60445d26f40e3374d8845b796c228a97220ee0dda747314209c` |
| `a4/ablation/pilot-source.txt` | 41 | `73b6b69162e94c72774327c4c47c240c52849c42864a47137a25c7424d9e5d4a` |
| `a4/ablation/pilot.json` | 24,011 | `27ae301dc61cf895860a84ab284f2553a024c140d8c827b9318427e3eafd42c5` |
| `a4/ablation/pilot2-after.txt` | 26 | `c0a79433783eff5c247c2ea26c465438432f569e92bd1c8b8ca7ba11a7d49e45` |
| `a4/ablation/pilot2-before.txt` | 26 | `44e1386ed52d13ff11c6036ab56561bcd8b694ee6f6773b583274a02375adc3e` |
| `a4/ablation/pilot2-source.txt` | 41 | `73b6b69162e94c72774327c4c47c240c52849c42864a47137a25c7424d9e5d4a` |
| `a4/ablation/pilot2.json` | 21,335 | `058d248f6d2304995ec2f4097e35076ffd87b5ad3ab98b9b2473ce21cb356b4a` |
| `a4/baseline.txt` | 1,430 | `b08613554991d790bdd6e7aab5504172bbcbcc8df49b7a20a4dbfc2c79b800a0` |
| `a4/campaign/a3p1.json` | 712 | `497611650285445da89f8d466cb63e7a5ebb220fa51643399be447942540720b` |
| `a4/campaign/evaluation.json` | 6,080 | `de9be7ea676c4a87ab4744fa9f722e75165b4e547868b65307cfb156ac5dfe7c` |
| `a4/campaign/harness-error-1/load-start.txt` | 62 | `4c6cffa9bfe5fac8b34d8228bd6e3db722ca8b32ea9d49461ebcc641d4355dcf` |
| `a4/campaign/harness-error-1/pilot.out` | 30 | `879b4e7f0585fa50e0f8ff6d0c73c41b17e26bbafb5c7b14f3dcce7c1d08fb5c` |
| `a4/campaign/harness-error-1/runs.jsonl` | 9,584 | `2cc975611209cc92bad837157ae254c6145df37b0820e79c4295bffbd7c46dc1` |
| `a4/campaign/load-end.txt` | 61 | `81830bdfdd2c0f77449a9a57d81793d650524d504506126211d2003210d0a765` |
| `a4/campaign/load-start.txt` | 62 | `a136ff5d386d48db861c5954484ab1a8d95f8d1440195e64ddae8b1fdb2c38b2` |
| `a4/campaign/main.out` | 299 | `38b003875f236bdaf9536236d2be86e25a30c9b652c604eeaf0bd422b071aa86` |
| `a4/campaign/pilot-evaluation.json` | 6,107 | `d919b61309c795168dcd2f7902204c1451b7786ca82673403624aa8141d4c338` |
| `a4/campaign/pilot.out` | 288 | `58626210fc57f319e6e59d2b51ba5f8e9ab4f1245d03a39013135da918cbdbdf` |
| `a4/campaign/programs.json` | 475 | `1f42b502764971bc6fcec63c75d1c23fd5ba6a4f4e0ca62e7774540f8cf0164f` |
| `a4/campaign/runs.jsonl` | 171,610 | `781060fdf84c693897938dd33370013ccace08c14db2ffa1e246c5d754bfdc12` |
| `a4/checks/defects-a4.json` | 1,105 | `f2f063a7996ecef8b545b6995ba839193efd25b069057aab2ba624c5ba937fba` |
| `a4/checks/sanitizers-engine.json` | 994 | `45bbb8a05780523e89dc5c02e2a3b147a7837a1a0041c60787928bfa7ac3560d` |
| `a4/checks/sanitizers-engine.log` | 2,681 | `cf0646dabcf7f8450aa8af160a1199bad3ea37f8c9c05b7754b74d806850a466` |
| `a4/commit-docs.txt` | 721 | `6de300b96bf7e131089067d7183ea2ba68015e1b99612c333e45410c2187b84b` |
| `a4/commit-testfix.txt` | 599 | `3b839a27caac65bf89897a7988ed3008b66820b0aa28f4e7b18ec9063ac47564` |
| `a4/commit1.txt` | 930 | `da989d3b214a1cef65d4d38b6e51d3af9ef36b166ca61b6ac107dd8b6edd7ccf` |
| `a4/commit2.txt` | 410 | `48a5f68434bccfb88eb34d5a45778401d25a77a92b89f39ba1e4e1f2749f3a64` |
| `a4/d18-0/evaluation.json` | 3,750 | `ab95417cb71d83add9e04df37e1f6e625473b7217c3ae0c7313c9ced77f3733f` |
| `a4/d18-0/tool.sha256` | 131 | `e536504f01cc8fe38c4500856acf1f12ff15ce97bec0e0027cf8919193e40ff1` |
| `a4/d18-0/v84-pass1.json` | 13,316 | `8cdff063ce1e7cb66e60eb0dff1e1fc33cf571c610616c4093b5131d1517b120` |
| `a4/d18-0/v84-pass1.log` | 2,141 | `8ac67463a8393dba6feef08f5da8fa1f1ffb44e2215825abb2354f1fac31a398` |
| `a4/d18-0/v84-pass2.json` | 13,283 | `fca4850b760443b30130649fd46deaffccf7246ef2a1b8b7a5a9e73121cbe7b4` |
| `a4/d18-0/v84-pass2.log` | 2,142 | `4e9cbaf9e8468fde2cb1eeb156b3db6bf9fb778065fe95e348b27d090ec42755` |
| `a4/d18-0/v85-commit.txt` | 41 | `435d281ae616ed3892c728b002d8ce289db0bbb4509a4173f4eb66ebf8ec98ac` |
| `a4/d18-0/v85-dirty.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `a4/d18-0/v85off-pass1.json` | 15,287 | `2edd8002462069bfd7a23164c8a66f57e96a0cc3a61bf569bf9c9bf7a1c778d6` |
| `a4/d18-0/v85off-pass1.log` | 2,136 | `67862ab84df76ddf942e7096fe99df4693b44393d59c8a9e6ea708cdb5eb041f` |
| `a4/d18-0/v85off-pass2.json` | 15,278 | `2ff62af6a633966a397984f418ecb759d89dbf6ddd8bc9e04691040c7a2522c1` |
| `a4/d18-0/v85off-pass2.log` | 2,141 | `55e91657ad246299f399cc67166e1ee695cd36b2224f06b8e1ed76a2bd6c7d81` |
| `a4/d18-0/v85on-pass1.json` | 15,233 | `e1e04c084dbfc79a26cff5c874598559cca9e408c8818a48836ea25667900ee3` |
| `a4/d18-0/v85on-pass1.log` | 2,139 | `cffd10cb08a861325e076ff05702cf829b32028282aa1140594015ea8f7c6723` |
| `a4/d18-0/v85on-pass2.json` | 15,284 | `39ba69931c0e9704c9435e95b9ac3b52a8f50c1eedbb5625947940c2ece6e90b` |
| `a4/d18-0/v85on-pass2.log` | 2,144 | `a555b6c1efd95abd3af6ef841d524c9a33d9b7f80c9dd3cd3877a252ff71c185` |
| `a4/d18-0.eval` | 2,868 | `970e6a7e5f944e40792d4c461eff6ffea326bdf556963aef6b9b4bd3b74ab532` |
| `a4/d18-0.load-before` | 61 | `0de632fc5c01986b59352c19950788fd2e9572f5e1da021eac10c86fd67f3acb` |
| `a4/d18-0.log` | 5 | `d117fa006ba9208500b2930ce69cbde436c647afa917cb7396a9bc9111a46dd2` |
| `a4/d18-3000/evaluation.json` | 3,578 | `055834845e87227922f8ad96919926ad8ae98433b64c7336da2380948b73af29` |
| `a4/d18-3000/tool.sha256` | 131 | `e536504f01cc8fe38c4500856acf1f12ff15ce97bec0e0027cf8919193e40ff1` |
| `a4/d18-3000/v84-pass1.json` | 13,293 | `790e659aaa56946a573dbf481ba0685ef2b2e91ea42c3486569a8aa921b01509` |
| `a4/d18-3000/v84-pass1.log` | 2,149 | `dd7aba8860d8090ca4f899bf0718e6d8f1b1a834602a15ce3dd5a096e87c7020` |
| `a4/d18-3000/v84-pass2.json` | 13,252 | `db7c006e40566fc27605ab326b2966461edbdbc62cc88337badf343448a96e2d` |
| `a4/d18-3000/v84-pass2.log` | 2,132 | `dfdcba3110af8c3ac4f155ca3bd711f53a92a8bedf2bb06f6e3246d30300df74` |
| `a4/d18-3000/v85-commit.txt` | 41 | `435d281ae616ed3892c728b002d8ce289db0bbb4509a4173f4eb66ebf8ec98ac` |
| `a4/d18-3000/v85-dirty.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `a4/d18-3000/v85off-pass1.json` | 15,266 | `ba45b0ef9306ef0f488c9e41c3aeb10c8a7e5728e60339da553f3aaf219ed394` |
| `a4/d18-3000/v85off-pass1.log` | 2,168 | `a877832cf26c2d9b4c40757304050fecdffd838d289c158d4dd864e454a60658` |
| `a4/d18-3000/v85off-pass2.json` | 15,272 | `fd501329bcbb0a79976f88451a3f7ea200d47683ef4f335facbb7079a10081bb` |
| `a4/d18-3000/v85off-pass2.log` | 2,142 | `3161d2f9c26164f14bfd9409e229af94f3accfe8fb2c73d7ea8b7f94c3839a64` |
| `a4/d18-3000/v85on-pass1.json` | 15,264 | `fb1f0132c59dc6f59ae8d559ef7c7dbf885b6041f1017880f66c62752233f904` |
| `a4/d18-3000/v85on-pass1.log` | 2,147 | `9a558d0c49453dea2de53d427d4b436c43c4863a5db613bdef221f5932d20cfd` |
| `a4/d18-3000/v85on-pass2.json` | 15,282 | `1238275fe2c83ce480a457544b3cbacb83460554edabdb11ed80b253b1929612` |
| `a4/d18-3000/v85on-pass2.log` | 2,159 | `df690d601f48cfbe31082cbb1a8d39b9a524643141f8f86a31a3c22e3ab8df61` |
| `a4/d18-3000.eval` | 2,696 | `2b63e6923a8d1e84177c69a198fd599898576ec3ce36b94e19b44809f08a3202` |
| `a4/d18-3000.load-before` | 61 | `3bd4b45104376e13bf91b31dfedc63d88fcb2f81d252a1a11357b0c49bf6d350` |
| `a4/d18-3000.log` | 5 | `d117fa006ba9208500b2930ce69cbde436c647afa917cb7396a9bc9111a46dd2` |
| `a4/d18.out` | 67 | `68256c30b43c6ffc207f47d6bedf5b271e3da93c660ff4e07ec7456eacc27e1d` |
| `a4/hosted/51048459252/jobs.tsv` | 785 | `ee073f3701ab7518b1ead8c0d4d42da3214c7acfde9988de730e3fcb0136ad0b` |
| `a4/hosted/51048459252/run.json` | 252 | `61eec0ae2f12ce283e722eef41c94e7271dac65ec161efa231b2151d3fc62dab` |
| `a4/hosted/51048459261/jobs.tsv` | 1,610 | `b6ef8713313b6d9ffc0f4c128722c508ea1ba4cd455d25df880f0a8f7a21deb3` |
| `a4/hosted/51048459261/run.json` | 253 | `42ff212268e5c753d335d991b75b1ef48efbaad21e35dfd32f3b3704222fc7c3` |
| `a4/hosted/51048459611/jobs.tsv` | 1,264 | `db4ad81a851a4cc48949f410a19ad36e3dcdc847c0093d830774092ce7dccec4` |
| `a4/hosted/51048459611/run.json` | 265 | `ab66a159c1d8e221917f436ac4c3db6ee17df9f0e4f8e12e9b279496ff7b2148` |
| `a4/hosted/51048466106/failed.txt` | 388,010 | `4085b23f57d7fc645447ba4df859c90c92b4ad3b8fea0f429163d2e08094bdfe` |
| `a4/hosted/51048466106/jobs.tsv` | 2,087 | `ae5a218428c86aed9bbb8594e83a578d333acb375695dc92134f57da87cc0bbe` |
| `a4/hosted/51048466106/run.json` | 265 | `346b57291a065b591f55ee200f070edcc68eaf25ccd4c1d2aae60ba25c6d7ab6` |
| `a4/hosted/51056625768/jobs.tsv` | 785 | `661a86173783254dd14197bbe41319306b44d2b041a241aab3eae709b751c443` |
| `a4/hosted/51056625768/run.json` | 252 | `f88c43a7ffe10a246c6722b12ee0118e78bd316db831b565ca90d27fb7289737` |
| `a4/hosted/51056625917/jobs.tsv` | 1,610 | `3a3454d9a15ce8eba024ba2847cb09d8828224c57f9a1c50fbe30f66df422e1a` |
| `a4/hosted/51056625917/run.json` | 253 | `4c8fdb55df61cd3b2402ce0e5abaa8479d84ffc28020ebbb65b374ad3ac5e146` |
| `a4/hosted/51056628700/jobs.tsv` | 1,264 | `8e281d9c535a7ac78d324c4a523db74d345233f282238d0c737a4ae6a868f8d9` |
| `a4/hosted/51056628700/run.json` | 265 | `9353b83c9b2a3f8965e6a8ce63296065317c0e68c1c2dd0da956196db0b8cec4` |
| `a4/hosted/51056635620/jobs.tsv` | 2,087 | `b9540a4ffa6aa0e4d7b8a89905f2aa219d0a8405f97385af928514bee7ab9336` |
| `a4/hosted/51056635620/run.json` | 265 | `1ab685c54723fc40ef7cb243159d9803fa3c8a86fd174722ac93c7aa7821a926` |
| `a4/prs.tsv` | 169 | `179892d4dc162e81f63d3c390f652685ed6f8b0163128fbb0e8ef9e0d86cc482` |
| `a4/rss.json` | 4,362 | `77123ada65f675d235cb5687fddca03e200ed2545f1e0bc10582dea23effe9c9` |
| `a4/verify-1/engine-defects.log` | 3,078 | `6a0b8026b434223a1c4709bb37af7b71c135a378221ce94f7a2cd2b83aaa8af2` |
| `a4/verify-1/engine-san.log` | 1,756 | `90739539755b5f7125558f3a984bd01712b975436036a0079a872de9a007165a` |
| `a4/verify-1/gate/pyright.txt` | 84 | `24741040427221b2280871ddf4cea90a6fc2a801091a8f78df076f8fdc474c9a` |
| `a4/verify-1/gate/ruff.txt` | 19 | `82b3e6a6c090a57601d22943bd23fca9218d1031dbe5a7b754092f9a156b4f18` |
| `a4/verify-1/gate/shard-0.log` | 1,467 | `ccbce698a79352bf913ea1afb138e3422d0f4199822b1531d4cf8da583c7a425` |
| `a4/verify-1/gate/shard-1.log` | 518 | `1a95aac73aef9a38a7a1472e0cb772c7ec0b691f9882bf628c7cb8316e429c41` |
| `a4/verify-1/gate/shard-2.log` | 2,149 | `0df347ad4bc2132f37d10bbd772271ae14d00a05c7468fb9bbee89686e249a5a` |
| `a4/verify-1/gate/shard-3.log` | 937 | `87cbbfbc5a845536e8d975326a5a44640408f17b0f1c20086b0896640c5d473e` |
| `a4/verify-1/gate/shard-4.log` | 282 | `b1d1107c275ee26856ec5bcc0e73bd359b5c98c8894d42e83cfa274a63936378` |
| `a4/verify-1/gate/shard-5.log` | 1,581 | `f2ecb4f94809e9f09525ed53642e587f804e9773879b9c4a4b4ba27c8070dce8` |
| `a4/verify-1/gate/source.txt` | 109 | `6cb8086470bd18979fd0c0c48d3a23317481fb6d69e432fb1f0e9583545fcc22` |
| `a4/verify-1/gate.log` | 380 | `ca2e92de6b0bfbb7678772a1f5f026aaf4a9ca4b388052239255b8564d70f584` |
| `a4/verify-1/head.txt` | 82 | `22499fce5fa4403a8fb8028cc4c0d8528fa55de40a258cf010c36e5a389e9ff6` |
| `a4/verify-1/load-after.txt` | 62 | `66f94975e09a81e014db3b81b69b474f90600ea31b76983c2d238c113ab85775` |
| `a4/verify-1/load-before.txt` | 62 | `941e0b34e56f305201d7017dc85ecd884cf678eb30e6d2a6a06361979a7b1bc1` |
| `a4/verify-1/runtime-defects/defects.json` | 22,003 | `b3def4035f639d5edfd3f4d8e1b8858cdb85c59144fb15557602966c0c89d181` |
| `a4/verify-1/runtime-defects.log` | 23,070 | `04bea92fff9de194de85b35c48db384d6178a2be6518118e47d8b95322d276f6` |
| `a4/verify-1/runtime-san/asan-allocation.log` | 13,785 | `8819d44f0348d590e525300cbdd6e41f4f11679ab8baf4444d73947b7dbd6d92` |
| `a4/verify-1/runtime-san/asan-check.log` | 545 | `835065b7f5b668da6951c2bd02a200e2f13831436ff3c196fe606759a8b7da4a` |
| `a4/verify-1/runtime-san/asan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `a4/verify-1/runtime-san/asan-program.log` | 1,109,303 | `8a8d322efcb1fd626cfcf609567537799caf83162f05da3e7f5bc09075585779` |
| `a4/verify-1/runtime-san/asan-serial.log` | 363 | `66ff808e3d334013a06f92a67493bbac7cd1b7740248e1451c30a95907450225` |
| `a4/verify-1/runtime-san/asan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `a4/verify-1/runtime-san/asan-tests.log` | 432 | `b6d0e010604d85d2dccd90a23f0ce2d7f0ba3488784b8b2ada8f9ace7216fe72` |
| `a4/verify-1/runtime-san/control-address.log` | 5,345 | `8e6667f9e1dbd1bd80f30380762ab34fb1455861c385ad94efa68e7855280af4` |
| `a4/verify-1/runtime-san/control-thread.log` | 9,947 | `67238ee9fd70545759ba6200e14432f80d502bc4b043ca5ccc9afb251f85c8d7` |
| `a4/verify-1/runtime-san/control-undefined.log` | 1,806 | `f3477ae9a87d9829484452a1c6542f200814a64caf39ca0a1ac83fa3808c1842` |
| `a4/verify-1/runtime-san/sanitizers.json` | 595 | `0050dbeed556004a171a086709812791531bb88a723084d903c216cf3876f176` |
| `a4/verify-1/runtime-san/tsan-allocation.log` | 13,786 | `eb28da5ddae6d67e329e8551d8fac0048056cf8f0baa80f7775d92c0ad7b6ad0` |
| `a4/verify-1/runtime-san/tsan-check.log` | 545 | `6057bfb86bc4300be27613c18ff0487e76be3d35bc1b1997494fdc02a2c88fc8` |
| `a4/verify-1/runtime-san/tsan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `a4/verify-1/runtime-san/tsan-program.log` | 1,109,304 | `5492142e38fcd7f5c23361253db70c053a93769091c849049eb613d3b1c71bb9` |
| `a4/verify-1/runtime-san/tsan-serial.log` | 363 | `a071ad72e5bf046475ec388d0b7643f87494292074b5f27ec32b7a2c64f3706a` |
| `a4/verify-1/runtime-san/tsan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `a4/verify-1/runtime-san.log` | 3,706 | `600f1454d872759b95bd7f309a88c62c871a5aa94455966375cae74d80b88838` |
| `a4/verify-1/serial-defects/serial-defects.json` | 15,159 | `e4972fa28cb85db34c9bddd8a3f41d3c69714ce008d870fe349cfc0e78fb4f79` |
| `a4/verify-1/serial-defects.log` | 16,192 | `1b85ecfcc80c765b8e6e3e8ac36a566022399e07b62aa28111dfc1a751edf2d3` |
| `a4/verify-1/status.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `a4/verify-1.out` | 1,058 | `243aef5532033950a551a3928669aab5dc5045f11b3789953cc1d8ec4eb60fa6` |
| `a4/verify-2/engine-defects.log` | 9,348 | `c50fbf727c922be4fc71ccada91a05116ea0483b3adf6ca53f3fb6a268b02c0e` |
| `a4/verify-2/engine-san.log` | 1,756 | `d810e36c8696b469da101952e824d1fd42b87ce0036f9b055300e6e772b90cff` |
| `a4/verify-2/gate/pyright.txt` | 37 | `6d88a1b220adb7a3d62092b6e38431f0b3fe8babe9864fab90e5849766260332` |
| `a4/verify-2/gate/ruff.txt` | 19 | `82b3e6a6c090a57601d22943bd23fca9218d1031dbe5a7b754092f9a156b4f18` |
| `a4/verify-2/gate/shard-0.log` | 852 | `0c6bbd21bc9bf95aa8c0ab762077ba5a8a26772c105e5f4d6e37cd917c671382` |
| `a4/verify-2/gate/shard-1.log` | 518 | `497d7ddd00b4a886298c4aa2c6cb6c5436d3daa464723fd3b63da5cf500b1f78` |
| `a4/verify-2/gate/shard-2.log` | 2,149 | `8aaf5e027d67c47aa60e8fe56ed6cea01864cc70e0689cb872a9feac27093e25` |
| `a4/verify-2/gate/shard-3.log` | 937 | `ed642e28b5542318b04432f93cdff6d92354eaf0383da5d0f8763835b68d7546` |
| `a4/verify-2/gate/shard-4.log` | 282 | `b7630b011ccaebe91b7b20c6bd580d5751634de9554bce50df758572b88e2371` |
| `a4/verify-2/gate/shard-5.log` | 1,581 | `ab1bf5906eb3e3875324c9e6dc4f68aff025beefb8d329cd1c5327a070627fe3` |
| `a4/verify-2/gate/source.txt` | 109 | `5450ee7b2530035d4c4f274e7a80e0c0dd178fe0252c00622bd983d1938a3f39` |
| `a4/verify-2/gate.log` | 251 | `2908f337c69127b56957796996a34be3983329b466d192a33c2021165dca73aa` |
| `a4/verify-2/head.txt` | 82 | `a95184eceed2644d0b081588c2d5facd015db15c1fac40944c9c03124a57d7a7` |
| `a4/verify-2/load-after.txt` | 62 | `e1c43f249d62a549cdcbb88db87ec15b305e86957d8d784eda164de002569d40` |
| `a4/verify-2/load-before.txt` | 61 | `c7dc92452bfc96075d4495fdebd3411a96ed8c0e9dd79c33ff94a179c2a54a44` |
| `a4/verify-2/runtime-defects/defects.json` | 22,312 | `fb5f8031e0ca6f951267f4f0283bc66b4f5ab82c7357c6c7215913ee7d1a1c24` |
| `a4/verify-2/runtime-defects.log` | 23,379 | `53106879e72bd3e9d4eda8454ee28da91fad38352c644e36adced7904e57f970` |
| `a4/verify-2/runtime-san/asan-allocation.log` | 13,786 | `bfb22365090be3f86164a4abe8002f3bb9363838d70e9355e752b43990e7d14e` |
| `a4/verify-2/runtime-san/asan-check.log` | 545 | `6057bfb86bc4300be27613c18ff0487e76be3d35bc1b1997494fdc02a2c88fc8` |
| `a4/verify-2/runtime-san/asan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `a4/verify-2/runtime-san/asan-program.log` | 1,109,319 | `96a55e45b6637a739493412539062107aa18caf7469af103bc6c976c2d82cf57` |
| `a4/verify-2/runtime-san/asan-serial.log` | 363 | `6990aa0076b2836cedcbea16d693a8f7fbfdb1837eb699eec7263d087d212826` |
| `a4/verify-2/runtime-san/asan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `a4/verify-2/runtime-san/asan-tests.log` | 432 | `84d4b4181d587eabad48cda34a5590d7c7a017286fdb168697636ff5af5709e1` |
| `a4/verify-2/runtime-san/control-address.log` | 5,347 | `1c97b913b03e4aa3e3d49a27912f0e1a3365bbfa16446d9b5b0e06c1fd377d07` |
| `a4/verify-2/runtime-san/control-thread.log` | 9,949 | `31a6184ad87ee7729ddcf9ff4ec6aec20209dde0c55a9044ded8981fbc890f69` |
| `a4/verify-2/runtime-san/control-undefined.log` | 1,806 | `862a7a59f4faec61b8dc21a754070a0652215199da0f65631193a3baff1fe60f` |
| `a4/verify-2/runtime-san/sanitizers.json` | 595 | `0050dbeed556004a171a086709812791531bb88a723084d903c216cf3876f176` |
| `a4/verify-2/runtime-san/tsan-allocation.log` | 13,786 | `525a9d987a643b1a027dce6bd02dcb3cf8b2f6b5b4fec3556a905c75f059d671` |
| `a4/verify-2/runtime-san/tsan-check.log` | 545 | `6057bfb86bc4300be27613c18ff0487e76be3d35bc1b1997494fdc02a2c88fc8` |
| `a4/verify-2/runtime-san/tsan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `a4/verify-2/runtime-san/tsan-program.log` | 1,109,322 | `543f6c9359f51b294d5c2beca968785ca61843c0e982edaa01a2b5321e6d2c4f` |
| `a4/verify-2/runtime-san/tsan-serial.log` | 363 | `6990aa0076b2836cedcbea16d693a8f7fbfdb1837eb699eec7263d087d212826` |
| `a4/verify-2/runtime-san/tsan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `a4/verify-2/runtime-san.log` | 3,706 | `88016213a3226241019c7bbbea56c939cf8c447ebafa182a9372274e08988283` |
| `a4/verify-2/serial-defects/serial-defects.json` | 15,398 | `8a5db74e575c3d238776c44eaf8aff7bdd295fc0eb96c598882dae88f29524ae` |
| `a4/verify-2/serial-defects.log` | 16,431 | `8ab2651f633aa888ba8565c9aa3f2c71ab34b8139ae54caf046857a1e1d9406d` |
| `a4/verify-2/status.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `a4/verify-2.out` | 1,041 | `45ad7f717e4219d3f2be973f4ae2bea960e2096da3c26a3f995465e137ce4d40` |
| `a4/verify-3/gate/pyright.txt` | 37 | `6d88a1b220adb7a3d62092b6e38431f0b3fe8babe9864fab90e5849766260332` |
| `a4/verify-3/gate/ruff.txt` | 19 | `82b3e6a6c090a57601d22943bd23fca9218d1031dbe5a7b754092f9a156b4f18` |
| `a4/verify-3/gate/shard-0.log` | 852 | `f0431415028e53a788f3c67e28f16ceec604c52ff308a1ff9862793bc6d74106` |
| `a4/verify-3/gate/shard-1.log` | 518 | `d7f8dfc006b1e59df0c8a255a732c8c281f366ea61e4955067dc3b04a59a7c99` |
| `a4/verify-3/gate/shard-2.log` | 2,149 | `495ac949d3ad44d361666ef4777595ee956e580ecb6edc642b6c47f5889c39c1` |
| `a4/verify-3/gate/shard-3.log` | 937 | `932cc612dee199bbd6b98bc06697ad336bb09b496a0990fe0d8c145ba156931e` |
| `a4/verify-3/gate/shard-4.log` | 282 | `857fd2a791a1b878e02efbc21b197cd6c72d3eae3bf7e325c087f024816fe026` |
| `a4/verify-3/gate/shard-5.log` | 1,581 | `4d0ea8af010225ff339d647876847fb670dd37974777c11279c10c302c9db9b1` |
| `a4/verify-3/gate/source.txt` | 109 | `2702064ce07b1637ed7ba482db4a5d7026f93c12f82d29613f0aac17bb619027` |
| `a4/verify-3/gate.log` | 251 | `3dc07a9e900620c750fda7ff34b9571070ac482395fa11b71bac7d72d2adb1f1` |
| `a4/verify-3/head.txt` | 82 | `04a1aa844ce07a9c3b04f4b4426acc6743c42140fdf3cce88edbebb726ae318f` |
| `a4/verify-3/load-after.txt` | 61 | `1c0f06beb37ddce07705f621121f62bb8ea2e7306a6432d309623136a4275bb7` |
| `a4/verify-3/load-before.txt` | 61 | `fcccfa7eb951d89bf5d4730436703fc226b38d7d7e0d79990e59fbde73499d94` |
| `a4/verify-3/status.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `a4/wakes-table.md` | 2,828 | `1df1e3528528413ec0feae6a5317ef6fcbde9f3fbe5c6fdc7fef67db0273c24a` |
| `a4/wakes.json` | 14,480 | `2f4916d2c49086517ec1b29101a6bdd45730f232a8e577381ab093bc536da20f` |
| `a4/wakes.out` | 3,277 | `511cf93f954dd4776352d6f4c65b6a8050b2822a4dfe032aa8ce7ece3d8b7a17` |

## Corrective campaign: verification of `94732a0` (`c/verify-1/`)

Tree clean at `94732a07cd3d27fb146220e54b12bf9bb09e0e84`. An earlier attempt was cut off when the computer was shut down normally. It is kept in
`c/verify-1-interrupted-shutdown/` and is **not** counted. The complete run started again from the beginning.

| Step | Result |
|---|---|
| Full suite, 6 shards, 126 modules | **1,479 tests, 0 failures, 0 errors, 0 skips** (539 + 233 + 180 + 199 + 159 + 169) |
| ruff; pyright | All checks passed; 0 errors, 0 warnings |
| Engine sanitizers (ASan/UBSan; TSan) | Program and 169 contract tests pass in each; the planted use-after-free and both planted data races are reported |
| Runtime sanitizers | Pass, 60 rounds; controls reported |
| Planted defects | Engine **83 of 83**, runtime **32 of 32**, serial **30 of 30** detected; unchanged controls pass |
| A4-T1 (`c/t1/`) | 10 of 10 alone, 10 of 10 beside 12 busy processes; with the byte limit removed the 4 native variants fail, as they must |

The suite shared the machine with an unrelated build for part of the run. That can cause a false failure, not a false pass. The sanitizer and
defect sets ran on a quiet machine.

### Corrective scripts

| File | Bytes | SHA-256 |
|---|---|---|
| `scripts/c2_fs.sh` | 1,381 | `254131641ffd542e51320f2dd8531a5ea4c1228699b188e63ba7b8296465a4c1` |
| `scripts/c2_wake.cpp` | 5,359 | `6ae376071f63a1953a956f3385e182ff710e67aa030452c8b7fc4574da618e53` |
| `scripts/c2_wake.sh` | 877 | `088942c4fe4ec9c92205965fad69bf25876a1ec70e22ecadc5011824eec499be` |
| `scripts/c5_cost.py` | 1,752 | `2af5d07f0c9e2d75ad5b5beafa539e8567c97c9b6e1c8cea4761a8a672358408` |
| `scripts/c5_pair.py` | 899 | `2261540d43608477d1e77759fbc8de59036617ed5c2c8c5cc546270f97269d18` |
| `scripts/c5_patch.py` | 2,822 | `604157371e48884a8607fa59ef2b9db0eaed16534d8eea22972b47fbae1bdafd` |
| `scripts/c5_probe.py` | 4,099 | `74779e9250e46b59a3895709d8743e04b1dca413d601e9019fbe3fa79ea80c7f` |
| `scripts/c5_probe_edit.py` | 1,153 | `4002a8380fbdaa292592310e0e89b1db4daa34c4097681301cbf2f249d71f85c` |
| `scripts/c5_quiet.sh` | 1,163 | `b7fa7199767f550abc5628f7ee7aa04b9cdfd763726257a246fe404d86144dd8` |
| `scripts/c5_quiet2.sh` | 1,163 | `1da7be1494b6e69e6fc752b8b8d03a22a81d940aafc4b1ee565f7243bbb0d193` |
| `scripts/c5_run1.sh` | 824 | `38660804514b555d0c5e1cf63ffa16b5f0c31efa023acd6ce279abf148e70b0b` |
| `scripts/c5_run2.sh` | 1,167 | `722a759b59d0b37d14a86e1c5aacb79a5464635c5a261e1df97cd6c1ab605b2c` |
| `scripts/c5_tail.py` | 2,179 | `94e83cfa440a954d9afc4181b620c3285d69024a1db41d0c293fdf67f3496689` |
| `scripts/c5_tail.sh` | 1,165 | `0ef9f975b255ffbd4e9aeebf182b34ca132d888700e6ee5561c9b2cf7f030da3` |
| `scripts/c5_tail_edit.sh` | 1,103 | `f824b811b267d67157f3d80896e88a7b8041df67c6a5019b678cca407a9200c0` |
| `scripts/c5_try.sh` | 495 | `e708a63f48b04839f005a2f4f70afc9c4f021fa4573af88c978e83fd6bcbf6f3` |
| `scripts/c7_campaign.py` | 3,818 | `43a278b7472ed4ce2558a07a5424ac7ade653da0190f74baaff919c84d998135` |
| `scripts/c7_diff.py` | 1,081 | `a8636fd4bf7f27dd032b580c295db0144fe60ed2c05f95e29f7d90c8c55df5b0` |
| `scripts/c7_eval.py` | 3,087 | `83a946f9043847c71bd17df1c147c4480833c5f43be7213754b895f458b03a62` |
| `scripts/c7_extra.py` | 1,130 | `2b4da23867dc47d92a54694027041cf279698d2ef6f735c5840117dd0c969242` |
| `scripts/c7_run.sh` | 1,363 | `f13f1ef092663300daa6d0272624e7f4ca005ab33e41d217e3902e44d5b21fb4` |
| `scripts/c8_defects.sh` | 1,038 | `310b8f4c6f946ee6512ec70a80e7277e4b455c42e308ad6a14ee9797bc603ca1` |
| `scripts/c8_now.sh` | 863 | `ac0fcaa4900c49e69bb1e983b6bedf324975aa0bb65a4e3b55c08ccaff8ba68a` |
| `scripts/c8_push.sh` | 989 | `b1a529a0fe77c6e5261cd9d8b7dd2252d42eaa0b529a6e0fafdb50c5f19f7ae4` |
| `scripts/c8_queue.sh` | 1,424 | `3e04942f7b2883c11616508bbc325a9305df0b121289530274f120e2af8d8763` |
| `scripts/c8_rest.sh` | 1,176 | `20d2c48dbad6821f715e2aab7e9f5b7a29bde01e3bef9bfbcbd50833c8c3692f` |
| `scripts/c8_t1.sh` | 1,057 | `ba25b8237f0fa3fd4ba9721c3039b8f93d245e0fb6f8e3388d7ea1af4c0cf325` |

### Corrective evidence files

144 files, same rules as above.

| File | Bytes | SHA-256 |
|---|---|---|
| `a4/hosted/51273256958/jobs.tsv` | 785 | `8d9e32c7d9fca45845bd0f4ca3e360d8ce99c963fbb031a32bd762bca6b06c61` |
| `a4/hosted/51273256958/run.json` | 252 | `5c8e027571b5d956d421718a4489017e7a4855845e56345f20abe692fa72e7be` |
| `a4/hosted/51273256959/jobs.tsv` | 1,610 | `ce6692046b132c91b129223161e86e2872ac2674d56f6245fb8753d04397cb7a` |
| `a4/hosted/51273256959/run.json` | 253 | `22a541c4ffd56493a92801b3bd2710a68f1cc63a7ad5ec706352b0b88a9f26ac` |
| `a4/hosted/51273257679/jobs.tsv` | 1,264 | `fc8c8b7ec39a7674e7787c7d69207f51ebc7f4e854431fb56c5d1b79d82a2f3a` |
| `a4/hosted/51273257679/run.json` | 265 | `2793154419f3206d3b1e0e0696cedea5081a281f9677f94921fd6a0875ebec94` |
| `a4/hosted/51273262815/jobs.tsv` | 2,087 | `ce323b9fced87c0d29d20ed1deebaf7bf50c6d63fbbc4a4e991394674bc9e728` |
| `a4/hosted/51273262815/run.json` | 265 | `8ad51682afce9061200222c14a40db53bf5b682f600bc58912b87ff892024955` |
| `c/c2/false-sharing.json` | 15,920 | `f1b7e31f6fb83e91a8045b487524a724a76a4551ded25a2cb2bb42dbb7caa82e` |
| `c/c2/fs.load` | 58 | `1fea9a1c330a6e0b2c17b78f54a5399e8caefa3b3113254aaf4239799c56c694` |
| `c/c2/wake-1.jsonl` | 6,755 | `56778bbd85b8b72729662e767b455abc24507e40e2a81a8e791c974fca12f2fa` |
| `c/c2/wake-1.load` | 58 | `bcb1e144c124779f889613ab388b0a1cd9158e06eafa071a025f39da6c9f9a25` |
| `c/c2-notes.txt` | 737 | `6f6561a569fbfc390e71f63cc63971d28044346ed64956859bf87bcfebc76a64` |
| `c/c3/NOTES.txt` | 1,759 | `25262b63c9bc52a40eb012fcfa004491908bd3222bfe286d23d2df999d20f606` |
| `c/c3/defects-placement.json` | 548 | `17ccbe524b63db88e5d5591e059650cfd650640c106cf3c8e472340c8702e24c` |
| `c/c3/defects.json` | 1,203 | `29c81364bbb748728f5192fd4d020a7a47f2d921237973ae75a94f8584802c76` |
| `c/c3/sat-baseline.json` | 6,501 | `ec8e6291fc9602f5226617ffcf27bf119d88be9523b6672f66f113d5126ee017` |
| `c/c3/sat-guard-1.json` | 6,498 | `67ea4d90b75ac8a46b20b9e735b8ef1f8a4142c65e849e8e158590041c0dc301` |
| `c/c3/sat-guard-2.json` | 23,582 | `247bf4493a59a521de44a80bd987391fa49bfc888ed507f804387c90f90674ca` |
| `c/c4/CRITERIA.md` | 2,477 | `a0acb18985d2ef506d8e2bdb73bd94608d3ae834ced7edc012e11bc17d41aac0` |
| `c/c4/defects-py-hyst.json` | 643 | `5b5527bfb8ccec12c0a0d94c3437d92ed4334e1d53d5882ff2fc39cf16709e63` |
| `c/c4/defects.json` | 2,781 | `65431e4fec4d74c37a604be5e4fb0dea2be9026b73264d4b43c7d0d17e54ce50` |
| `c/c4/sim-1.json` | 42,441 | `ace218e54e04a652b851a92620e0feff6a15b8eda28b5b56b7b9ceb22d710663` |
| `c/c4/sim-2-candidate.json` | 42,452 | `eaef3b6995374b5f893460444ace994b885931c8f5e8d3e8a6eba85fa6abb986` |
| `c/c5/NOTES.txt` | 1,254 | `3af97bc00499e69262caed805f6bec3ef51ba195bc87f1375a64b7c719247a81` |
| `c/c5/cost-pair-1.txt` | 390 | `06e2cedcc2fa57c9d60a27ec38e91b10e74dea1cd32167c2aa27f1fab8f66d90` |
| `c/c5/probe-1.jsonl` | 4,199 | `ac2c644680d0d8bdb7365e69ed509373de245be01e87e103378bd27b73d97b8c` |
| `c/c5/probe-1.load` | 58 | `5294efdbb33681363ca092d5683005293736f59e1920dc8bd4aa2c70b6c6b417` |
| `c/c5/probe-2.jsonl` | 8,028 | `841d127844e1d4473a2a604c1c46f7e1d05d8c8fa9631e19273c63d39bfb77ce` |
| `c/c5/probe-2.load` | 58 | `76e87d488dbd5f43bbff61afd28f8dfaa644698c5b98a45d4d1e9085c27b3be4` |
| `c/c5/quiet-1.jsonl` | 5,860 | `f8ce3210e764232dd36e175942802d32c46efd4ff69478f449df1292ee511aa8` |
| `c/c5/quiet-1.load` | 56 | `935b133aa7e607f65e94751d39351ba95c356d651389268b395cfa132dbac01f` |
| `c/c5/quiet-2.jsonl` | 6,342 | `020a31fd161e73b3e8736df0fd9343727d50a94abdaa2abe78e9861c9b90cbb6` |
| `c/c5/quiet-2.load` | 56 | `a4035802d3504ef0012abfb215413d6c10323d1a87252517c7f680f7c02f5b1b` |
| `c/c5/tail-1.jsonl` | 10,642 | `82413177e4bc67b61a1a8d7ff8778862d42a7446516ca9f17dc7777b39cf98f0` |
| `c/c5/tail-1.load` | 61 | `a747e4a9aa6b679890b8b4c415f5173c487de845fb78d3c92cb5c09230fb1b3a` |
| `c/c5/tail-2.jsonl` | 8,202 | `d200ec1b620271c468f92dcb27c6470b5f6e287c06185a43a72633d915688816` |
| `c/c5/tail-2.load` | 56 | `a042ccb56c19b6f0c4f09bc82d6288516eb750860be8380e9742988df7f3276f` |
| `c/c7/PREDECLARED_RULES.md` | 1,518 | `d1a4d33bb023791a3b3a5c1ec8128f334d25121b7bf66099759f45bb69b815f7` |
| `c/c7/campaign/diff.json` | 471 | `6ac4fcbdc917e7de6581f9ca47f2a284f0baa39791a3773916916503cc050119` |
| `c/c7/campaign/evaluation.json` | 5,881 | `865b35684cd9cdb4a3c90858b339ca27aae559d00501c446c471cd95184fa2dc` |
| `c/c7/campaign/pilot-evaluation.json` | 5,907 | `d36437827927d2c68ea8e7345c88b68cbb6341c195ca5b52ce33f8850c8a65ae` |
| `c/c7/campaign/programs.json` | 330 | `5451b22b418d1fd443e6cb368c943b7463663e4b1112314487690434b6a22857` |
| `c/c7/campaign/runs.jsonl` | 160,201 | `07de58e04d9446fe0ab603173580a75f2d15882ce95896636af3c15ea30e85fe` |
| `c/c7/d18-0/evaluation.json` | 3,756 | `faab48eaea45f436f9f1d16660cdb857444591a56e524c1d624b33ed4e49f835` |
| `c/c7/d18-0/tool.sha256` | 131 | `e536504f01cc8fe38c4500856acf1f12ff15ce97bec0e0027cf8919193e40ff1` |
| `c/c7/d18-0/v84-pass1.json` | 13,302 | `48098a2c7d1485f7552277d8e6c9641c78c1eec09d692997f6752a9e199800c3` |
| `c/c7/d18-0/v84-pass1.log` | 2,153 | `4addf2fe6e629cd8668ea5ebdaf41512852a8c4281037b23133ab1451dd6cc5f` |
| `c/c7/d18-0/v84-pass2.json` | 13,294 | `60db7b669829a62e239326797c0f1d9c64474a0b88df31d632e8df5d6a21fd69` |
| `c/c7/d18-0/v84-pass2.log` | 2,152 | `a81db7b92ea0a234ffeb2aa53c98b5982e1d87866857349707b22eec84980178` |
| `c/c7/d18-0/v85-commit.txt` | 41 | `c4924145a85470ac4c0424e8f069e2d14d7eb05a6a0b007f1814b4641c623cbe` |
| `c/c7/d18-0/v85-dirty.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `c/c7/d18-0/v85off-pass1.json` | 15,298 | `74183a6eec40c93157e42e51c716c02f2b6ea28b154758f5002d798b67b10f14` |
| `c/c7/d18-0/v85off-pass1.log` | 2,149 | `581c07316493e41099e7d0cb2dc8bce576a71aee56b2d12049fd48a2fe8fdb86` |
| `c/c7/d18-0/v85off-pass2.json` | 15,323 | `342a9c425a02e45f7d611ad69cd6414d2eda597de75f5210fc182e58939c49db` |
| `c/c7/d18-0/v85off-pass2.log` | 2,169 | `97f35a31f15c4c8a8512532e06104d884e266b5cfd9366245d3a9ad20544637e` |
| `c/c7/d18-0/v85on-pass1.json` | 15,290 | `1caa13ee4b25ae9596a6398ebf4764c3672596616981a3bec4212affee7e7b71` |
| `c/c7/d18-0/v85on-pass1.log` | 2,174 | `6a6feb07b1a2d2f1bef230c2dc4a3c6dfb66b8186a066987a5bced52ffd189f7` |
| `c/c7/d18-0/v85on-pass2.json` | 15,278 | `5be1be36b317311f4f1ad895050ea331c728505bf1bf55de5e436e41e0e0d1ee` |
| `c/c7/d18-0/v85on-pass2.log` | 2,162 | `fd1a7222f7f89bc3ccab9f998b7c1a1346b8c9a7e2242939d89212942327f8db` |
| `c/c7/d18-0.eval` | 2,874 | `5a9bd94246e49647991c44fa9989dd7d06f143a48a0451f0ede69409d8d69913` |
| `c/c7/d18-0.log` | 5 | `d117fa006ba9208500b2930ce69cbde436c647afa917cb7396a9bc9111a46dd2` |
| `c/c7/d18-3000/evaluation.json` | 3,587 | `1f3d10792d46b5099728023f76bac6f2c02f22cc25247be976ebd63daee70a5e` |
| `c/c7/d18-3000/tool.sha256` | 131 | `e536504f01cc8fe38c4500856acf1f12ff15ce97bec0e0027cf8919193e40ff1` |
| `c/c7/d18-3000/v84-pass1.json` | 13,240 | `ed767b9dae368e969bbf3ab036d3cec9fb90de89293f9d17957968aa07f70696` |
| `c/c7/d18-3000/v84-pass1.log` | 2,152 | `62efb82521ce4dca0ddaad43e26a9b54ec5b51a781bd2b61ea96bb555711f8ed` |
| `c/c7/d18-3000/v84-pass2.json` | 13,262 | `3db9511a8840b1eaa3fb0fc057ad597e16226bf30e81890190ec90c7b735dc87` |
| `c/c7/d18-3000/v84-pass2.log` | 2,133 | `56f86832a068d1b4a499ec4c79fcaf589a5ee5b584495249418a672a6facc1f7` |
| `c/c7/d18-3000/v85-commit.txt` | 41 | `c4924145a85470ac4c0424e8f069e2d14d7eb05a6a0b007f1814b4641c623cbe` |
| `c/c7/d18-3000/v85-dirty.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `c/c7/d18-3000/v85off-pass1.json` | 15,258 | `9fffd477acbc2392ff1a844f3cf21078734852d41486eafe9edd9156551c4ec8` |
| `c/c7/d18-3000/v85off-pass1.log` | 2,136 | `0bed3f353201b3dc9f8cf5a548460f0bc18156f8c2611264399d4df76b9b7125` |
| `c/c7/d18-3000/v85off-pass2.json` | 15,272 | `0112597ca0a922ceab475aa1210c3ebbb7190c1d31959f3e9ec7a4358d4251eb` |
| `c/c7/d18-3000/v85off-pass2.log` | 2,137 | `cac23819913104afc2c9fc0b67a4b939c7665eb0afbecfb48b5085a407542a9c` |
| `c/c7/d18-3000/v85on-pass1.json` | 15,317 | `0f30600da356296da8aebfa0e6cfa199ff271807b54b9b2ca56837b26df14c96` |
| `c/c7/d18-3000/v85on-pass1.log` | 2,150 | `1c682633cafae1c7331568ee034332b21193de80eb8c0be21ce505c8e2bb938c` |
| `c/c7/d18-3000/v85on-pass2.json` | 15,328 | `87b25db1b101bf7c62698f58d59794a39a04f9377717acab4e96df191dcb52d8` |
| `c/c7/d18-3000/v85on-pass2.log` | 2,167 | `5130d32c8094cb04c51539e6a99e87f533f3e1fefb13ba2e06133f35e2e3ed40` |
| `c/c7/d18-3000.eval` | 2,705 | `1f306bce778ce44ca1d3176acfe39859fd1bed9ce7e3fcd8b4ad18119d753d06` |
| `c/c7/d18-3000.log` | 5 | `d117fa006ba9208500b2930ce69cbde436c647afa917cb7396a9bc9111a46dd2` |
| `c/c7/head.txt` | 41 | `c4924145a85470ac4c0424e8f069e2d14d7eb05a6a0b007f1814b4641c623cbe` |
| `c/c7/loads.txt` | 280 | `b2f058bbd3edc3c3e892684eb963709527368923af61281a13fa1ac1b46314fe` |
| `c/c7/wakes-1.json` | 14,481 | `de226be389ba0bcedd5b5a3ff63fe57598bccc78c29ac8302adad7ba9313a188` |
| `c/c7/wakes-1.txt` | 3,280 | `178d4b2a71b5cf76df97bba79ee8357edcef8d7ddef203b5c247811d7dd7b42d` |
| `c/c7/wakes-2.json` | 14,480 | `28e04b04b834f3b5e55b90ca75a17eb2eca6ac9a4760732b07111364105313c8` |
| `c/c7/wakes-2.txt` | 3,279 | `f6c0925829b7d09c02d76303c22e1551f373063e1ff6e32ba4b17f296c2d8906` |
| `c/c7/wakes-3.json` | 14,481 | `95e789dbd9dff1a344fb21cdaedb7fb155c80160992fbe3a0b3ad09c47056be9` |
| `c/c7/wakes-3.txt` | 3,280 | `6d9cd66bca978493cc885f69a881a99b56d8c31e89e1bd084d2de5bf52df5e42` |
| `c/commit-c4.txt` | 1,554 | `ac9c74e619f6106da4338ef81a2ac817bc74a59a60f34a4b434275d87abbca57` |
| `c/commit-c6.txt` | 844 | `2394e455e1cbbe144b02d9f8edd36c2b9a79243f0a2d7800437a7cb655b54c74` |
| `c/t1/defect-limit-removed.txt` | 232 | `e63f063ba1253a973587e3b10fd088abe0a5376102e4b4fbeca6e7687ac90d70` |
| `c/t1/loaded.txt` | 260 | `c6a976c70e4f4ceb62199b3ce4e195f4d4b9fb72ea0325f0465b5ec2f66a8e21` |
| `c/t1/quiet.txt` | 260 | `858f5f5b1849f47e02a0e8f5461afa71b85202ee180ef851f8dfaffcb19d0b8b` |
| `c/verify-1/engine-defects.log` | 10,232 | `478e9e2b41818e26e709946d2214547c837fbcab817b793c2f1b9cd4c01d3b40` |
| `c/verify-1/engine-san.log` | 1,729 | `9ac016f9706c88ee543edd61c1302aaf33978c183d925e291f221f54473378eb` |
| `c/verify-1/gate/pyright.txt` | 37 | `6d88a1b220adb7a3d62092b6e38431f0b3fe8babe9864fab90e5849766260332` |
| `c/verify-1/gate/ruff.txt` | 19 | `82b3e6a6c090a57601d22943bd23fca9218d1031dbe5a7b754092f9a156b4f18` |
| `c/verify-1/gate/shard-0.log` | 887 | `a8a84881a23a31f3b1c7e21bcc115d311bfe0574e96ab233b870de9ed2eba42a` |
| `c/verify-1/gate/shard-1.log` | 530 | `ae64611a3d02de26f92cc5741cb058ad780f7f0ec83d6b122d7ba36a9829e87f` |
| `c/verify-1/gate/shard-2.log` | 2,148 | `3ff665142c4d8e696f8fa6e8348beadbfa5e86a31afe4b1c50abaf14dbe10734` |
| `c/verify-1/gate/shard-3.log` | 687 | `328b088803f9bd65ba8ddd62f7842590328a14f8488466663333fad7f286a2b3` |
| `c/verify-1/gate/shard-4.log` | 546 | `810858a8b56453a2062d471efc84e1a595d036c9973f62aa689575bc4fa0dd64` |
| `c/verify-1/gate/shard-5.log` | 1,581 | `8905692bd0a670f6b56e3e279bcef86acf53ab334d542edcd176acc26c1b0400` |
| `c/verify-1/gate/source.txt` | 109 | `2c8af9bf875bb958072c4a14f696ee582a3669546d1ebdf344aa8d689c4fd252` |
| `c/verify-1/gate.log` | 253 | `f6b43c80be3433e02360dc07d5f7c8a26ee995a55906a0134a379a133c8f103c` |
| `c/verify-1/head.txt` | 82 | `3029c42110c3dcc709b65afd04d17cceefa1aeaeb49d89ae8aed420b4c5ff0c1` |
| `c/verify-1/load-now.txt` | 111 | `2c001f2708850c5e366892cb929dd5fd15b50532ca62be8c38183451849b21b7` |
| `c/verify-1/load-rest.txt` | 154 | `5730fb7adb48aa21713b11601a2ef6547c268b1153613fd58557a79ea4fd0564` |
| `c/verify-1/runtime-defects/defects.json` | 22,002 | `7c64d7e6e1a2acc2f74ffff6ab4489dc82393e0a35aa1467381285734fc3e03a` |
| `c/verify-1/runtime-defects.log` | 23,044 | `9cd462b67911aff93c34ae27178e4f3b5f38bab4ad65f5a40396dc6819cd9d67` |
| `c/verify-1/runtime-san/asan-allocation.log` | 13,688 | `be2f80bc4707c65ead7b4d30069c9adf61ca0b7e4a27949dd3c064a25812d8fe` |
| `c/verify-1/runtime-san/asan-check.log` | 545 | `835065b7f5b668da6951c2bd02a200e2f13831436ff3c196fe606759a8b7da4a` |
| `c/verify-1/runtime-san/asan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `c/verify-1/runtime-san/asan-program.log` | 1,094,327 | `772efe5f47797c59fa0ae593922242137e487a8e758fa3ae43739035abe8aad0` |
| `c/verify-1/runtime-san/asan-serial.log` | 363 | `362ec4b56c457d807f72178ce07a53ac4e1ccaa8ceb090bb1bae5022c0eb2f49` |
| `c/verify-1/runtime-san/asan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `c/verify-1/runtime-san/asan-tests.log` | 432 | `beb3e658080c921ff8b949a8cf444f215d95ecf659527820f2d66215feffb7a4` |
| `c/verify-1/runtime-san/control-address.log` | 5,345 | `5f62b9119cf65d6d9fa392994e3f28b0d03b813023c1a16d08ed1087327cb692` |
| `c/verify-1/runtime-san/control-thread.log` | 9,947 | `bccd6b0ede87c50d14ba4fc2f37d415dfd7c21447af68dde63bd66292486add9` |
| `c/verify-1/runtime-san/control-undefined.log` | 1,806 | `5735f6b85fcda08364a7a5fc1d13504785782c0ebfec3146dad18463676bb362` |
| `c/verify-1/runtime-san/sanitizers.json` | 595 | `0050dbeed556004a171a086709812791531bb88a723084d903c216cf3876f176` |
| `c/verify-1/runtime-san/tsan-allocation.log` | 13,687 | `8ab2cb32a16a20a47a3d36c9715dccfff4b2e3e2aa9cca456dc3924cd182c1bd` |
| `c/verify-1/runtime-san/tsan-check.log` | 545 | `6057bfb86bc4300be27613c18ff0487e76be3d35bc1b1997494fdc02a2c88fc8` |
| `c/verify-1/runtime-san/tsan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `c/verify-1/runtime-san/tsan-program.log` | 1,094,317 | `dd77245105e288b97b0605bce7da78b6727c3a9d0f5413c9cd2676f649ac1993` |
| `c/verify-1/runtime-san/tsan-serial.log` | 363 | `a071ad72e5bf046475ec388d0b7643f87494292074b5f27ec32b7a2c64f3706a` |
| `c/verify-1/runtime-san/tsan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `c/verify-1/runtime-san.log` | 3,678 | `d0feed008c64d4b95699e504f0a4c537d2fe98ddcd0fa2e6ee09b9527996dbb9` |
| `c/verify-1/serial-defects/serial-defects.json` | 15,297 | `d7ffe5b001ed56696f6b63ff055d26f40025b5c8123e433bb4f6518c5f673129` |
| `c/verify-1/serial-defects.log` | 16,306 | `6c4ca5c66ad8285ac99f95cfbbf937078338d429b7026c0725ff9e99d1b332eb` |
| `c/verify-1/status.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `c/verify-1-interrupted-shutdown/gate/pyright.txt` | 37 | `6d88a1b220adb7a3d62092b6e38431f0b3fe8babe9864fab90e5849766260332` |
| `c/verify-1-interrupted-shutdown/gate/ruff.txt` | 19 | `82b3e6a6c090a57601d22943bd23fca9218d1031dbe5a7b754092f9a156b4f18` |
| `c/verify-1-interrupted-shutdown/gate/shard-0.log` | 172 | `e3312b56362005e0c5df99023276847b7cd7da47dcbdd1903b4956d1831d826d` |
| `c/verify-1-interrupted-shutdown/gate/shard-1.log` | 99 | `951ada436138da7555d7e456b99d9f7032bc0eb4ec7be4a2e7113cacd7cdb642` |
| `c/verify-1-interrupted-shutdown/gate/shard-2.log` | 1,987 | `9f28a23b9104dfd405242fae38cb9911c1b3564232889a4d544a1cf83aff8938` |
| `c/verify-1-interrupted-shutdown/gate/shard-3.log` | 687 | `0fc8ad1349a8f7e62ca2a94cbcc5ff11e8f8193bb9dbe1e6f8a9374688160a0d` |
| `c/verify-1-interrupted-shutdown/gate/shard-4.log` | 6 | `895361ffbf88d5a8c40d47f8dd3d03df2042ca9360d08738bcbb4faa39495404` |
| `c/verify-1-interrupted-shutdown/gate/shard-5.log` | 1,581 | `9ad0591d8a78a998d0803fb1da9f52ae65d69799281119a0bd2526c15c6a2057` |
| `c/verify-1-interrupted-shutdown/gate/source.txt` | 109 | `2c8af9bf875bb958072c4a14f696ee582a3669546d1ebdf344aa8d689c4fd252` |
| `c/verify-1-interrupted-shutdown/gate.log` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `c/verify-1-interrupted-shutdown/head.txt` | 82 | `3029c42110c3dcc709b65afd04d17cceefa1aeaeb49d89ae8aed420b4c5ff0c1` |
| `c/verify-1-interrupted-shutdown/load-now.txt` | 73 | `98360b6e091dc566621e1b3c3338970bc47f09bdc9447a5f5ff5930028892721` |
| `c/verify-1-interrupted-shutdown/status.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |

## Upstream-assisted campaign: verification of `f9fdfc8`

Code commit `f9fdfc834ee41a84b5050b318dd632c2535b3baf`. The verified source (`u/verify-1/diff.patch`) is byte-identical to the commit.
Script: `scripts/u_verify.sh 1`.

| Step | Result | Skipped |
|---|---|---|
| ruff, pyright | clean, 0 errors | — |
| Full suite, 126 modules | **1,479 tests, 0 failures, 0 errors** | 0 |
| Engine sanitizers | ASan with UBSan, and TSan: 169 contract tests each, clean; planted faults reported (1 of 1, 2 of 2) | 0 |
| Runtime sanitizers | All programs clean over 60 rounds; address, thread and undefined controls detected | 0 |
| Planted defects | Engine **88 of 88**, runtime **32 of 32**, serial **30 of 30**: 150 detected, 0 missed; the unmodified control passes | 0 |
| Engine coverage | 753 of 765 lines, 627 of 692 branches | — |
| Hosted CI, Clang, ARM64 | **Not run** for this commit | — |

Five planted defects are new and cover hashing. Three of them need a CPU with SHA instructions. Elsewhere the tool reports them as not
applicable, which is not a pass.

### Endurance, one hour

`scripts/u_endure.sh endurance 3630`, all six runs at once for 1.01 hours, judged by the unchanged `tools/endurance_criteria.py` (E1: upper
bound of the memory slope below 1 MiB/h after 20 % warm-up). A 60-second trial came first; a wrong check in the script was corrected
between two trials (`u/trial/`). The latencies below show stability while six runs share the host. They are not performance results.

| Run | Captures (cancelled or killed) | Records written | Memory slope, upper bound | E1 |
|---|---|---|---|---|
| Native `immediate` | 122 (13) | 8,539,577 | 0.0001 MiB/h | **PASS** |
| Native `colocated` | 122 (13) | 8,539,506 | 0.0014 MiB/h | **PASS** |
| Native adaptive (64, 2 ms) | 122 (13) | 8,539,574 | 0.0011 MiB/h | **PASS** |
| Native `batch` 16 | 122 (13) | 8,539,587 | 0.0019 MiB/h | **PASS** |
| Capture cycles in a Python process, native engine | 1,526, and 169 kills | 2,880,175 | **12.6 MiB/h** (slope 9.8) | **FAIL** (A4-F6) |
| Capture cycles in a Python process, Python engine | 1,529, and 169 kills | 2,836,588 | **1.21 MiB/h** (slope 1.01) | **FAIL** (A4-F6) |

- **Records:** nothing was refused or failed in the four native runs, and admitted = written + discarded in every capture. Only cancelled
  captures discarded records, 535–616 per run. All files verified, and every killed capture recovered to an unbroken prefix.
- **Resources:** threads and descriptors were constant. Highest queue depth 65–71. Shutdown took at most 3.1 ms.
- **Latency and writer:** median CPU per event and offer p99 changed by less than 1 % between the halves, except adaptive's p99, which fell
  from 67 to 61 µs. Longest waits: `immediate` 20.3 ms, `colocated` 6.8, adaptive 4.3, `batch` 16 21.6 ms.
- **Adaptive state:** 939 target changes in every 30-second capture, almost all in its burst part, constant over the hour.

### Why the capture cycles fail E1 (A4-F6)

The resident memory of the native cycles moved in steps of about 3 MiB up and down, stepped to about 44 MiB after 30 minutes, and rose by only
0.4 MiB after that. Three follow-ups (`u/leak/`, `scripts/u_leak.py`, `u_leak2.py`) separate memory in use from memory held:

| Follow-up | Memory in use |
|---|---|
| About 1,300 short captures in 8 minutes: `f9fdfc8`, `f42f154`, one allocator arena, Python engine | Flat in all four at matching states |
| The endurance mix with kills, 7 minutes, 3 seeds each of `f9fdfc8` and `f42f154`, 2 of the Python engine | +9 to +30 KiB over 162–179 captures; the same for both libraries |
| Allocation trace of 116 captures | Small. One item grows with every opened client: a named logger that is never released (A4-F7) |

- The native engine itself does not leak: its four direct runs are flat over 8.5 million records each.
- Live memory explains well under 1 MiB per hour. The rest is memory the process holds but does not use. The step to 44 MiB was **not
  reproduced** in the shorter runs, so its trigger is **not established**.
- The previous library behaves the same in the follow-ups. It was not run for a full hour, so an effect of this candidate is unlikely but not
  formally excluded.
- The hour was **not repeated** to look for a better result, and the criterion was not changed. **E1 is not met for these two runs.**

### Not reproducible from the repository alone

The measurement scripts and raw rows below are in the local evidence store, not in the repository. The hosted runs of earlier commits
keep their logs on GitHub for a limited time. Small file reads were made on the machine during some measurement runs; no builds or tests
ran beside them.

### Scripts and evidence files

| File | Bytes | SHA-256 |
|---|---|---|
| `scripts/u_after.sh` | 376 | `a19a4eb2619b79e92b15b92ddda68d14cee6ae62f83db1f2d16d6044b6602cae` |
| `scripts/u_apply.sh` | 945 | `cfabdbd534c8a934ee8f41f74d0a38a981c8074f80d545797f772347a2c18258` |
| `scripts/u_attr.sh` | 1,749 | `f37e3d1d831d808ac114b4dd2691059744873f99ef5d664523f39b0ae6a2b6c8` |
| `scripts/u_closed.py` | 1,976 | `4d05060da79d957eff9d5ddf5c989c5a9a3856eff6581de211c42ac86ddedaf7` |
| `scripts/u_closed_eval.py` | 863 | `c750e25f33f9e0f3ff3bae4147c2dce9befc168d805403c31b243602a38f26fb` |
| `scripts/u_commit1.sh` | 1,332 | `ba217d50e31c7d2d11ba6db4327bf525d4cef031a00ee577a5434e4f338ffc85` |
| `scripts/u_commit2.sh` | 501 | `6c1c3bc0ab5fe7e4821ae4eafd6acafb555d3a85b867c8f1f2b7642607bf29b2` |
| `scripts/u_docs.py` | 8,520 | `90a0451fb56e7dab0c454ee47fc00ab5d141c33f39d1e6f14fa2eaa3744af0f7` |
| `scripts/u_edit_endure.py` | 409 | `e264e6bfa58a4531c8fc5c47324f3bc963a7cc48c49c262ddaac408bfc32fb97` |
| `scripts/u_endure.cpp` | 5,012 | `a82546ff50217ce838110f63c69174d55505f39147964f30ff4f144dbd545ca7` |
| `scripts/u_endure.py` | 2,443 | `5a95989635ec26a41d65b4996e08d2fc649e8b2133196a8c33632c34a6b43382` |
| `scripts/u_endure.sh` | 1,393 | `ed4b84355acf5d7d9e774801efd6280d4545f824937c03ef0872532435662843` |
| `scripts/u_endure_sum.py` | 1,670 | `3b49ff2a21200afde43513b1c7a4e905c170847d21870e3b7699e8bbb493a9b5` |
| `scripts/u_extra.sh` | 954 | `6719d98f31d6bd646e5f24cdbd9c5db157cacfeee5f3b0066868c04cfb504947` |
| `scripts/u_impl.py` | 4,008 | `c09960e349916db63809edfb2716fd1f7e6fc8f8ca867c6b6ee3e7f5c9292af2` |
| `scripts/u_leak.py` | 1,585 | `2850ce439b785e1b060e6c03faa7487c53bd5b5c4c1ab95c15ce2a9fc456b3bb` |
| `scripts/u_leak2.py` | 2,361 | `eb9c0e214fbde8560a0dbe90f446c0179c6bc4f1a7b20cd4e2550810e7da1853` |
| `scripts/u_links.py` | 1,123 | `a6ea1265a95d3abf34707dd5c25907ae168805c1488cf9fdb0be1417ca585b0b` |
| `scripts/u_load.cpp` | 5,270 | `a8785fbf2dbecec98594b243c4a00475105302472bf291abf75a0bad0e618262` |
| `scripts/u_native.py` | 1,512 | `c61dbc416b16b637113fda9d2b251254efec91a49c82d1b14d4ec4f88d04c0d5` |
| `scripts/u_native.sh` | 757 | `a70e01a261cc1723a7824c415d9f050e50464f560febcbcd30edc5ef8f659abd` |
| `scripts/u_native_table.py` | 1,266 | `3e76c02ac142d4e8c91aac8e7eff3dcb582fc85bbb8afe12e61f191cad325de1` |
| `scripts/u_outcomes.py` | 757 | `dbf9de17383c74b75c6fc4c5a720a818fc7a3bf3c380d28bfab4d31eccdc1141` |
| `scripts/u_phase.cpp` | 4,417 | `fe0e6afd4645b517147911811a61c119ca9ac7a6ce99ead9264f75b8a195c6ba` |
| `scripts/u_phase.py` | 2,583 | `9da2d1af3d500b9aa6b3d5b42bc39f49e29ef759711b585888d4374adc660a5d` |
| `scripts/u_phshort.py` | 946 | `aafd4ba7e7ec4b2696df1f691f125089ee51a9c9098d1c1d45cd53a352fe5507` |
| `scripts/u_pins.sh` | 449 | `e3af769d18db7cc7237c7178d32eacac3a9eaad4c68a00e1ddc9b1d39774731e` |
| `scripts/u_proto_patch.py` | 6,245 | `c2a7bd4ea7dbeb0f81f6c56b3c19a59a3cb1bb607234c55580980937091423ec` |
| `scripts/u_py.py` | 2,473 | `c926cf7cf9a393062e9a631d069890ed716e83181b59a81d0108715e6230ee72` |
| `scripts/u_py_eval.py` | 2,030 | `164a8f0b408ee500347fd585d2047eaedd0c8523d141888a7c1ab4392b322f70` |
| `scripts/u_read.sh` | 996 | `b8cdafbf69a36433cc0ad73b9a62ba549624e9262bac49ca87264ac074bafa1e` |
| `scripts/u_run.sh` | 835 | `6e798a2e73a1bed5d8b6863d7b527d48f102ef957146661685832b70f6c46b18` |
| `scripts/u_sha_patch.py` | 4,041 | `2cb2693095027425011f4e37ebf22c02b2c77efd3f04c20fdd71e2a65ab33b99` |
| `scripts/u_sha_test.cpp` | 1,065 | `ea94b06ec95af5a8ef501def2671d12a87527cdf602d09728fe14b971302a07a` |
| `scripts/u_short.py` | 882 | `feac55c099cc20e0a7b2750b0b9ecb68a84d1baf1fac912ceb4e2d3bc6ae1347` |
| `scripts/u_verify.sh` | 1,174 | `3dfa0a4752a797fb0bd444651b8f1da81db0d31d1ca0c045fc685a5868aac9b2` |
| `scripts/u_verify_capture.py` | 1,256 | `41152022fe0ea2f5f169dd5791c5929f1c3a6c2b756e57252c27956575b2eb7f` |
| `u/PLAN_CONFORMANCE.md` | 2,296 | `e947a54545b67f5667bdc64ed46ef722507e90c4fd5a81309daf81a7db4d726c` |
| `u/PREDECLARED_RULES.md` | 2,090 | `1c84a985d16d9267188c81d2909e70542322b2682be70b963bc844c7eadfc97b` |
| `u/candidate.txt` | 41 | `619fc0e6354a5bb9a57b395cd3c6c531ac2c707f8d7adbad2b4c90bf68ca50c4` |
| `u/closed/campaign.jsonl` | 111,212 | `e36784db44338f77ad856db6ab86472b4595a1d0404aae7465c41595930d9043` |
| `u/closed/final.txt` | 1,031 | `d8ed0ac22c9e928ae831936f1ec3d81905131776bf04b1df4e5437c3e27c1919` |
| `u/closed/log.txt` | 434 | `7cc5f032c640a6ab4954752200eb41f3cd80d89dbbfa7fff3ceff5d73c1fd52e` |
| `u/closed/pilot.txt` | 1,045 | `6421cfe97ff63a2ac56a461a5b286d0d9410909168264c696c4d154495011e1a` |
| `u/closed/trial.jsonl` | 5,557 | `e71da3a01e216e2f7f89ef53ac0b4bb3acbed0193216ccec3bcca911936087e3` |
| `u/endurance/adaptive.e1.json` | 722 | `51ff23f170ad0ab4b6822c0243fd588d50c74b42a1791c41a250df046826ee6c` |
| `u/endurance/adaptive.jsonl` | 63,542 | `8056a43413576c6fe3eb89fe85616068258d7705ee917a41c712734e06895033` |
| `u/endurance/batch16.e1.json` | 735 | `120e2cb47255a9bc2f16df31f677286f869ac7436d1c2afe1136538826700ad6` |
| `u/endurance/batch16.jsonl` | 63,200 | `6f73f973f4b1baeee41cbf2c954284d2033c15862fc50e7c10f787bf9cab4d1e` |
| `u/endurance/build.txt` | 272 | `3727c1e1fa9077c6c91b3d7c837478d8113825e8a4d22f17743f9c6604474317` |
| `u/endurance/colocated.e1.json` | 720 | `36d256c1c920c9092ab19f3a6ffd29c282abf052287626301d6ea09d9e661dd6` |
| `u/endurance/colocated.jsonl` | 63,078 | `9bfe09c1db65a4d774102bc122e458683672f97e806fbf268802a891306942f4` |
| `u/endurance/cycles-native.e1.json` | 801 | `e6ad3f3ec1db371af5ad9ef29cc0bdf5cd0323d9b1ce09cb17ba02a5fb6ae9f4` |
| `u/endurance/cycles-native.jsonl` | 14,702 | `d55187831e4d93c25cb6a137b6f1b4793e986f86d49d0c26339565bb3b370457` |
| `u/endurance/cycles-native.txt` | 321 | `a6f063e5ca4fc4a188cbed75e325d61468720ffbb7576d30c2e5f9001f69a3a7` |
| `u/endurance/cycles-python.e1.json` | 799 | `2f928afa22874cb87299a8707c972b648d433501d1b1b1b9298d4b4dc021c7ba` |
| `u/endurance/cycles-python.jsonl` | 14,701 | `b3614b8967c6fc8490b5135308274c1d673d322acfe6aa5eaff060b277211ba5` |
| `u/endurance/cycles-python.txt` | 321 | `69e7037e6c8997c735e9f35ebb85814c1d132317a674d7377a0077a960453891` |
| `u/endurance/environment.txt` | 324 | `ae7048e832f79335718864d886912cf129a4d3b9405091ef29f1ad522315aeb1` |
| `u/endurance/immediate.e1.json` | 720 | `8ef3e941e0510a1ffb4c43bd7d3f628c13c4453a50836d587b9ca89533546e14` |
| `u/endurance/immediate.jsonl` | 63,331 | `44c0fb7ebc8cfa3e18a5251ed6ff95d9c2aa4dbd271a1da932a517802e65c317` |
| `u/endurance/policies.txt` | 7 | `7a2a9c7be9c2c52b37ef239890ec1e600d912368f4bbf61818a3e38601cf1a5a` |
| `u/leak/mix-base-1.jsonl` | 5,082 | `8d9bfde4b5ab08d256f8667263a793914d6ad081f2254c36ce011ecaf8bc16d0` |
| `u/leak/mix-base-2.jsonl` | 4,915 | `bf0fd255777f1ccb1fd48105b49c37d49a31e801815862677cc6dbfd58276f8c` |
| `u/leak/mix-base-3.jsonl` | 5,081 | `7db4828b053b4fec9583103a539789dcfbc401109805f4183b99f9bee84f2efa` |
| `u/leak/mix-candidate-1.jsonl` | 5,082 | `331f51f34ee28c0ef7919ad2d291036e1d6cc075546adeb56f90858c08c746c6` |
| `u/leak/mix-candidate-2.jsonl` | 4,915 | `1850286e1567ad3cdd0ca1a7120a2582344efd6fd74d55c488f147851353805f` |
| `u/leak/mix-candidate-3.jsonl` | 5,081 | `a18a6894f12c1d5ba9aac852e56e6b82e26f44ffa4ce9424ffc35980a774e72f` |
| `u/leak/mix-python-1.jsonl` | 5,050 | `b522ea5d6feccf7f7f986d7a60bced59800e6695f776e930afdcba21d4ef49d1` |
| `u/leak/mix-python-2.jsonl` | 4,884 | `b4093216aaf0879ee3e2aa6a1c90dadcbab309a15c061e3a2e57eda6f897936d` |
| `u/leak/native-base.jsonl` | 11,925 | `fa8316b4e94f425cbe7e2eb8706d75c8558ede6447c9c84975d8b2dd36e6178e` |
| `u/leak/native-candidate.jsonl` | 11,916 | `9d89731b39d8d4859cbdbeebc63e9f950a4ab33f4616648f0df150fc5b93b8ca` |
| `u/leak/native-one-arena.jsonl` | 11,976 | `8582cb77f8ee814b2ed14aed5098af26d9ffb8d2dd12a5918670eb72d08d35e5` |
| `u/leak/python.jsonl` | 11,900 | `0711d5eb0e6d5021079189775ff969992e863305cb93feccf8ee67c278ac21a1` |
| `u/leak/trace-native.jsonl` | 4,863 | `27638476b023123367872e481c7ba73fcd8d895cbaae82eb0d5adacd9b55bb2a` |
| `u/leak/trace-native.txt` | 1,646 | `6a1cecbd28b86a8c6a4eae0df1b6eee83f5353314de525aa1804c3434860489d` |
| `u/leak/trace-python.jsonl` | 4,859 | `8ae0f28e3f1622274a21969380c6cf5e92514eec3338f68db3e582f0753cba83` |
| `u/leak/trace-python.txt` | 1,522 | `c25602d5bca957c6ad616cd17304e6c221bfdf52f920d0fd2fcb1cee92e51e97` |
| `u/native/candidate.jsonl` | 275,655 | `cd7255a127fe53ef9f74a2f89e076ebc3aa9ed7e955d794d8be7ffdcd0502a9e` |
| `u/native/candidate.txt` | 21,005 | `5467405cb27fd975b476e885b77e30eb8c7bf257c67d7d760a870a1034321aa6` |
| `u/native/pilot0.jsonl` | 55,069 | `1a3e449518f17581cacd7c90eea1cd3b103b8dcf8860471f512186ccf7492196` |
| `u/phase/candidate.jsonl` | 130,577 | `5c91c77d14eaa793d29756192b9484c530f9d6807b0bcf21e9f4f7560160ed60` |
| `u/phase/candidate.txt` | 18,272 | `af22a65c107a038027696273421b88d06dcf884ec95dcacd0beefbbbb3d28903` |
| `u/python/campaign.jsonl` | 311,314 | `ce6b60b8c598aebb194ecfed5febdf646207093915bfe59eba363a765fa66887` |
| `u/python/final.txt` | 9,508 | `95a996fb099d7867ab91bccb3f606a3a8d93598a70c40ad5736ff561d114e86d` |
| `u/python/log.txt` | 157 | `2cbd35af4380475dab4d2d87ee8eaeb7831c44e45c1ecad231760c8bcd3cdb74` |
| `u/python-trial.jsonl` | 40,869 | `4f199a8840f8aad00a322f6cd0d677cfbcab41d230bb799d3a9b727bf57dc3ea` |
| `u/trial/candidate.jsonl` | 55,123 | `a5cc122515239b4de1dceed9d6c35d56c7ccb48064cbc6314170f9dc89f3eaa2` |
| `u/trial/candidate.txt` | 21,005 | `575f9f6431c53ff2eb5befc49f727d847004eca37bc2daa685bafa86c52a3b67` |
| `u/trial/endure/adaptive.e1.json` | 404 | `8ef4372ad29d68a4ec7dd541b98927a62c4b4b3e9f01790668638f2d33f366dc` |
| `u/trial/endure/adaptive.jsonl` | 1,681 | `9c69c3e3265e6d3d51bbc0bdf160cc96377179d281d94b3e4069a6b4b7a0af29` |
| `u/trial/endure/batch16.e1.json` | 416 | `3e2c011816e319c00b648b0537a4631ea082ee16ebe8c0085a19cf5a0531009b` |
| `u/trial/endure/batch16.jsonl` | 1,672 | `310bd7a6d5456accaf5eb3f5dd1e2156c08ed0339476045b32274d97caf48639` |
| `u/trial/endure/build.txt` | 272 | `3727c1e1fa9077c6c91b3d7c837478d8113825e8a4d22f17743f9c6604474317` |
| `u/trial/endure/colocated.e1.json` | 405 | `1c57d89afcfdbcb4e6238e79f9c0aad94dd0363d5178680cc7af3c731f5c19ae` |
| `u/trial/endure/colocated.jsonl` | 1,669 | `b7764d644fa95ebafa4fd1dc442afa2a1d655dbe33edfb9a706930b7f4c528a3` |
| `u/trial/endure/cycles-native.e1.json` | 422 | `0ef9bb27b559bcb7dbb177f0b0f705afa6d36367c528affc98b6a3602cc76477` |
| `u/trial/endure/cycles-native.jsonl` | 594 | `a14e3ff3bd46990bdd0a1a3a98594d9a1bfbaba713060dad43eefeff788e3b1f` |
| `u/trial/endure/cycles-native.txt` | 311 | `9ad963f2b1373b50e361ae17191305884763c9d0db575925952d3669cd290017` |
| `u/trial/endure/cycles-python.e1.json` | 422 | `d9a9023468c0b1de628d97c950b710d7c24cf1fd3fcddd8535c7390544dc8343` |
| `u/trial/endure/cycles-python.jsonl` | 594 | `505f63afe1afd76b0465bc091333c6005adf9ed1d86afda2795fb4434e9dc830` |
| `u/trial/endure/cycles-python.txt` | 311 | `32355a28e6b9ca9f523ab11b5f6f3b671b22f7a9d32e25aa012c500cf8867b6e` |
| `u/trial/endure/environment.txt` | 324 | `9b37757fb222bba4f37a0ad6bb6a067eca22241748683b874450a9ac50902879` |
| `u/trial/endure/immediate.e1.json` | 418 | `10f8af78b71ae0bee140c08b6c57a218439abff5639492194df431cb8f4d915e` |
| `u/trial/endure/immediate.jsonl` | 1,675 | `fc04ff6a4889ffcd655e07765e66a4108684e4b25257b67b818b032caa0f30d8` |
| `u/trial/endure/policies.txt` | 7 | `7a2a9c7be9c2c52b37ef239890ec1e600d912368f4bbf61818a3e38601cf1a5a` |
| `u/trial/endure-1-harness-errors/adaptive.e1.json` | 204 | `113587f42e405b502453d07db047e81ce886dcefee1c369bb6f5188db2d0da47` |
| `u/trial/endure-1-harness-errors/adaptive.jsonl` | 1,756 | `470b93b8c5da5fdc2d1c45801c1dfa83b15461f3c6a87fd7f97d28238e9728fc` |
| `u/trial/endure-1-harness-errors/batch16.e1.json` | 203 | `6183b6e2d984f1eae40cc5aab7ee3a4c558a2f4b168cd20165fc5f9200b3c516` |
| `u/trial/endure-1-harness-errors/batch16.jsonl` | 1,744 | `b1e0bfcdbfd28b6ff4789d48047b6897c2475ed0e4c8806a9c12c8b2572ff18b` |
| `u/trial/endure-1-harness-errors/build.txt` | 272 | `3727c1e1fa9077c6c91b3d7c837478d8113825e8a4d22f17743f9c6604474317` |
| `u/trial/endure-1-harness-errors/colocated.e1.json` | 205 | `40a2de2bcd566cf856a7dd1de6e09fc2cb719e4e57865e93897fa19ad9c6a283` |
| `u/trial/endure-1-harness-errors/colocated.jsonl` | 1,740 | `a2af53ae624a617ae40ba72028677d4f6d519006db43701c34174226e380e387` |
| `u/trial/endure-1-harness-errors/cycles-native.e1.json` | 245 | `d107e98a70295d84dcee62bb700f0a6b06646f25725ae067d6d151d4524ff89b` |
| `u/trial/endure-1-harness-errors/cycles-native.jsonl` | 547 | `9116a8185868d1ffc8f1ef5b08cf357042264a81cb1460df13ffdfaade5a9a87` |
| `u/trial/endure-1-harness-errors/cycles-native.txt` | 1,087 | `3473288db3e347a88a7a5bb1e208ad119661ba1951dea1f600a436bb5360f4d2` |
| `u/trial/endure-1-harness-errors/cycles-python.e1.json` | 245 | `b27faaeaeea07d06822dd0318d2455f4ae45a330a8579ed7a0885fe61bd30708` |
| `u/trial/endure-1-harness-errors/cycles-python.jsonl` | 547 | `318e971b4483cf4e65d1eebd2c5ddcec75231d7351499ab4a50647cfb01dc715` |
| `u/trial/endure-1-harness-errors/cycles-python.txt` | 1,087 | `3473288db3e347a88a7a5bb1e208ad119661ba1951dea1f600a436bb5360f4d2` |
| `u/trial/endure-1-harness-errors/environment.txt` | 324 | `16b8633541e8a08e5dd610cb9d79f8fd7db45d37b544b9eeba21278749e7d8aa` |
| `u/trial/endure-1-harness-errors/immediate.e1.json` | 205 | `7392f745e3dba322994256091b9afe0bda6e98ad5275042a1106243fa96ac8e8` |
| `u/trial/endure-1-harness-errors/immediate.jsonl` | 1,745 | `f5dc4018fa4c4dad6be9b5f22b1023a3a133431253544dc6775381b44576e23d` |
| `u/trial/endure-1-harness-errors/policies.txt` | 536 | `cb60790885cb3da3e20c06e9ec223a64dc4beff87b23336e89177cb5bc99f9d9` |
| `u/trial/phase/candidate.jsonl` | 26,066 | `00271291d096971ade31ec74e99c6bce2566e124a9f0c50020423fc87ad626b8` |
| `u/trial/phase/candidate.txt` | 17,802 | `8d8b27ca4eb6c11854aae3a658fca781a4d1547a6554cebcf422a496242259c0` |
| `u/verify-1/diff.patch` | 10,131 | `66be6d67ef97d233971105e28007864cea70f44f0b1025cf284e09eb9dc68d36` |
| `u/verify-1/engine-cov.log` | 1,579 | `46564a12a9d86f85d6c6d8d45920b4e72830352adc8fdef028b894a581af7157` |
| `u/verify-1/engine-defects.log` | 11,085 | `80f4507982e0ebb8fe602760bb8891ec63a1d71f4f1ab28683f93fd926d46962` |
| `u/verify-1/engine-san.log` | 1,729 | `3500c0540fdcadad1c6efec1cc53fd6d6e3c904d9a0462d227de0495556c44c5` |
| `u/verify-1/gate/pyright.txt` | 37 | `6d88a1b220adb7a3d62092b6e38431f0b3fe8babe9864fab90e5849766260332` |
| `u/verify-1/gate/ruff.txt` | 19 | `82b3e6a6c090a57601d22943bd23fca9218d1031dbe5a7b754092f9a156b4f18` |
| `u/verify-1/gate/shard-0.log` | 887 | `51c893adb8d5acf6c2d0f18215ee8c7b0ef03bd62e4c56a4329b9553cef14966` |
| `u/verify-1/gate/shard-1.log` | 530 | `fb02f842e1cfccbae085851d3d5944dcc538dfd2536ef17dd6ca98e3c0cc5a42` |
| `u/verify-1/gate/shard-2.log` | 2,148 | `727831c22ba4fa10935338c62981b1e5cd91a880e889c39ebb9b5f1e3da4af1c` |
| `u/verify-1/gate/shard-3.log` | 687 | `de0ae14b828fb512e6bd1248dfa144f5aae2bd778d5e7963752cb4e72146dfc0` |
| `u/verify-1/gate/shard-4.log` | 546 | `c54e3845aaa34cd4be11d19835a9ea8acea56521bf0ec4af303348a5e00c13d1` |
| `u/verify-1/gate/shard-5.log` | 1,581 | `d54f33823eded3f43dc4beff062f589faf374b210be871284772fa510b6039e9` |
| `u/verify-1/gate/source.txt` | 109 | `e955095cd841d94017005045e956aa05f5dd7c428d701655437d3de6661024fa` |
| `u/verify-1/gate.log` | 253 | `7d99a7c7beae6d13552eac223a00c439cca73c063501730edd763b6bdcaa7a51` |
| `u/verify-1/head.txt` | 41 | `443c63a55a5db603a16f8a6ecb5e39ffa93509752c876db2fb849b89f8a054a8` |
| `u/verify-1/runtime-defects/defects.json` | 22,144 | `1e293d620ea22aca030240bffe4ebd9ff524a0e9663e491dbe0266b52cc9d8a7` |
| `u/verify-1/runtime-defects.log` | 23,186 | `3b1853e65469d49ed9aaecabcc1312576d8f2f01eab73064ef8ded51810e15ca` |
| `u/verify-1/runtime-san/asan-allocation.log` | 13,884 | `4891742a492c285e240b28e6fc4d40bcd471be48f0126632f6c892df8fd283df` |
| `u/verify-1/runtime-san/asan-check.log` | 545 | `835065b7f5b668da6951c2bd02a200e2f13831436ff3c196fe606759a8b7da4a` |
| `u/verify-1/runtime-san/asan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `u/verify-1/runtime-san/asan-program.log` | 1,124,291 | `1e56a899da2d8afeaf5ab03a9702ff2db61f0c8e8af0193d96c3675e37be12be` |
| `u/verify-1/runtime-san/asan-serial.log` | 363 | `362ec4b56c457d807f72178ce07a53ac4e1ccaa8ceb090bb1bae5022c0eb2f49` |
| `u/verify-1/runtime-san/asan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `u/verify-1/runtime-san/asan-tests.log` | 432 | `e33d1fc90ae39d101680e8dc7eb43507f36e88d08f5aaad16f856cf811ec142e` |
| `u/verify-1/runtime-san/control-address.log` | 5,347 | `9d28a829a29223e048e59fb946ce010d213692610fd4a12bfd4f4a83380fd7b4` |
| `u/verify-1/runtime-san/control-thread.log` | 9,949 | `1c17dd002812bca4991b9d6071683e86421c83be42b92d260e850336ece10b52` |
| `u/verify-1/runtime-san/control-undefined.log` | 1,806 | `ff06d2f8026620e0fc6e490787d55c3654c9094352f3b9e6d6be4ec72cbf954f` |
| `u/verify-1/runtime-san/sanitizers.json` | 595 | `0050dbeed556004a171a086709812791531bb88a723084d903c216cf3876f176` |
| `u/verify-1/runtime-san/tsan-allocation.log` | 13,884 | `ff2ca77a316373157095b139b5f055de99362fe150837f961e23413f74c6f004` |
| `u/verify-1/runtime-san/tsan-check.log` | 545 | `6057bfb86bc4300be27613c18ff0487e76be3d35bc1b1997494fdc02a2c88fc8` |
| `u/verify-1/runtime-san/tsan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `u/verify-1/runtime-san/tsan-program.log` | 1,124,289 | `9892fbfb89244e09802d9ee182f7b2dd33aaac65f9fa226386ff5a1d1e74977f` |
| `u/verify-1/runtime-san/tsan-serial.log` | 363 | `66ff808e3d334013a06f92a67493bbac7cd1b7740248e1451c30a95907450225` |
| `u/verify-1/runtime-san/tsan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `u/verify-1/runtime-san.log` | 3,678 | `d0feed008c64d4b95699e504f0a4c537d2fe98ddcd0fa2e6ee09b9527996dbb9` |
| `u/verify-1/serial-defects/serial-defects.json` | 15,297 | `d7ffe5b001ed56696f6b63ff055d26f40025b5c8123e433bb4f6518c5f673129` |
| `u/verify-1/serial-defects.log` | 16,306 | `89ac2d37dbfbef839f75019dec2965c57b277cabb8cf5db76985552f4e54f1a0` |
| `u/verify-1/status.txt` | 110 | `d167339d8da42c063526de9cbe8b75a6e1f55a72bdc7501a410755986e2c3d8a` |

## Architecture campaign: verification of `0fa4bd3` (`v/verify-1/`)

One run on the exact code commit; the only uncommitted file was a document. A few short checks ran at the same time; no timing
result was taken from them.

| Step | Result | Duration |
|---|---|---|
| Full suite, 126 modules in 6 shards | **1,482 tests, 0 failures, 0 errors, 0 skips** (536 + 227 + 186 + 208 + 156 + 169) | 254 s with ruff and pyright (both clean) |
| Engine sanitizers: ASan with UBSan, TSan | Pass; planted faults reported | 226 s |
| Runtime sanitizers | Pass, 60 rounds | 267 s |
| Planted defects | **153 of 153**: engine 91, runtime 32, serial 30; unchanged controls pass | 955 s, 333 s, 258 s |
| Engine coverage | 761 of 773 lines, 631 of 696 branches | 42 s |
| SHA-256 against `hashlib` | 600 inputs, whole and split, with and without the x86 path: 0 differences | `v/sha/` |

### Endurance, one hour, final code (`v/endure-final-2/`)

Limit: the one-sided 95 % upper bound of the memory slope after the first 20 % must be below 1 MiB/h.

| Series | Hours | Memory, MiB | Slope, MiB/h | Upper bound | Result |
|---|---:|---:|---:|---:|---|
| `immediate` | 1.016 | 4.42 → 4.52 | 0.00 | 0.00 | PASS |
| `colocated` | 1.016 | 4.44 → 4.54 | 0.00 | 0.00 | PASS |
| `adaptive` | 1.016 | 4.48 → 4.57 | 0.00 | 0.00 | PASS |
| `batch:16` | 1.016 | 4.44 → 4.56 | 0.00 | 0.00 | PASS |
| Python host, native engine | 1.009 | 35.65 → 36.27 | -0.62 | -0.05 | PASS |
| Python host, Python engine | 1.009 | 34.50 → 35.39 | -0.22 | 0.76 | PASS |

Each native policy ran 122 captures, 13 of them cancelled, and admitted 8,540,122 records; admitted = written + discarded + failed in every
capture, with 0 failed and 0 refused. The Python engine has the least margin: its bound is 0.76 against 1. The six series ran at the same time.
Files were read and small text files written during the hour; nothing was built or benchmarked.

An earlier attempt (`v/endure-final/`) ended after about 33 minutes when the desktop app restarted. It is partial evidence only: not a pass and
not a failure. This run was started once, in full, on the same commit.

The failed run of `f9fdfc8` stays in `u/endurance`.

### Evidence folders

`v/arch` (comparison), `v/bcna`, `v/honca`, `v/py`, `v/root` (predictions, probe, diagnostics), `v/mem1`, `v/mem2`, `v/sha`, `v/upstream`. They are local and
not part of the repository. Rules fixed before the runs: `v/PREDECLARED_RULES.md`, `v/DECISION_MATRIX_RULES.md`, `v/root/PREDICTIONS.md`.

## Final campaign: verification of `c8c116c` (`v/verify-f8/`)

| Step | Result |
|---|---|
| Full suite, 126 modules in 6 shards | **1,494 tests, 0 failures, 0 errors, 0 skips** (548 + 227 + 186 + 208 + 156 + 169); ruff and pyright clean |
| Engine and runtime sanitizers | Pass; planted faults reported |
| Planted defects | **156 of 156**; unchanged controls pass |
| Engine coverage | 761 of 773 lines, 631 of 696 branches |
| Before and after A4-F8 (`w/f8/bench/`) | 300 runs, 6 paired blocks, 25 workloads: nothing measurably worse. A few figures are better by 5–9 %; with this many comparisons that is probably chance |
| One-hour endurance (`w/endure-f8/`) | Five series pass, one **fails** ([memory](V85_A4_MEMORY_AND_RESOURCE_IMPACT.md)) |

An earlier start of the endurance run ended at once because Ubuntu shut down between two commands (`w/endure-interrupted/`). It is neither a pass nor a failure.
The verification ran before the commit (`v/verify-f8/diff.patch`). The product code is identical. Three lines of one C++ test were added afterwards, a retry while a new thread
still has its start-up signal mask, so the full suite was run again on the next commit, `74a1425`: **1,496 tests,
0 failures, 0 skips**, ruff and pyright clean (`w/gate-product/`). Sanitizers and planted defects were not repeated: that commit changes no C++ file.

File reads and small document edits were made during the endurance hour.

### Memory defect A4-F10

| Evidence | Folder |
|---|---|
| Three-hour run on `c8c116c`: steady growth | `w/e1-long/` |
| Isolation by activity; eight copies of the endurance program for 70 minutes; regression tests before and after | `w/leak/` |
| Three-hour run on `74a1425`: pass | `w/e1-fixed/` |
| Rules fixed before the runs | `w/PREDECLARED_E1_DIAGNOSIS.md`, `w/PREDECLARED_F10_CONFIRMATION.md` |

### Commit-points prototype (`1a7e489`, not part of the product)

| Evidence | Folder |
|---|---|
| Matched comparison, 912 runs; checksums before and after; score, sensitivity and paired tables | `w/matched/` |
| Forced kills: first campaign on a busy machine, repeat on a quiet one | `w/crash/`, `w/crash2/` |
| Planted defects: first run 8 of 20, after new tests 20 of 20 | `w/mutants-first.json`, `w/mutants.json` |
| One hour, prototype policy | `w/endure-commit/` |
| Rules fixed before the runs | `w/PREDECLARED_COMMIT_POINTS.md`, `w/PREDECLARED_E1_DIAGNOSIS.md` |
| Full suite on the prototype branch | 1,494 tests, 0 failures, 0 skips, `w/gate-prototype/` |

Results and limits: [architecture selection](V85_A4_ARCHITECTURE_SELECTION.md).
