# V8.5 stage A4: test and sanitizer evidence manifest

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
