# V8.5 stage A3: candidate manifest and evidence checksums

## Candidate

| Item | Value |
|---|---|
| Commit | `5de54c5e5a1fc432e7cb10b79115d1800c5c0d14` |
| Tree | `5efe1cd753f12f9a1f83f487d3b870e405fff2c7` |
| `native/` tree | `2eadf50a0cf7e62a8a633d3af1df365390aebdf3` |
| `pi/` tree, unchanged by stage A3 | `ca5f1deba0337cef95945fea21ada6a8575b079c` (stage A2: `ca5f1deba0337cef95945fea21ada6a8575b079c`) |
| Stage A2 qualified source | `0101ee19fe633ec6be3ee6721d4a1deadea69162` |
| Stage A2 documents | `9e5db91fa13013da2d4d8775619d8011e18ab8c9` |

The commit that adds this file changes documentation only.

## Evidence

119 files. Paths are relative to the campaign evidence store, outside the repository. Compiled programs,
capture files and downloaded hosted artifacts are kept there but not listed.

| Path | Contents |
|---|---|
| `a3/PREDECLARED_RULES.md` | Measurement rules set before the first performance run |
| `a3/alloc-before/`, `a3/alloc-after/` | Allocation reports, A2 source and A3 source; `alloc-after-prelim/` is an earlier A3 build |
| `a3/controls-1/` | Runtime and serial planted defects; an engine run stopped at a stale defect text |
| `a3/controls-2/` | Engine planted defects, stopped after one miss (kept) |
| `a3/controls-3/`, `a3/room-check/` | Full engine set; five repeats of the corrected control |
| `a3/sanitizers-3/` | Runtime and engine sanitizer builds |
| `a3/gate-3/`, `a3/gate-3.log` | Full local suite, ruff and pyright on the A3 code |
| `a3/perf/` | A2 and A3 performance runs, with process lists before and after |
| `a3/hosted-*/` | Hosted run records |

| File | Bytes | SHA-256 |
|---|---|---|
| `a3/PREDECLARED_RULES.md` | 1,772 | `bb5d728155531239e41e405ce15fb162efd476e615d7d17cf8bfc159a93e4d2c` |
| `a3/alloc-after/report.jsonl` | 9,636 | `fa6e7cfca8735e950b51c8c5eacdf4b40b133cb818c0c7a2821d4fe97043dcff` |
| `a3/alloc-after/sites.txt` | 4,142 | `20a686044f9e746fc8e07ce314b602f01432e639ce7c3156f30d42fb5e2efd75` |
| `a3/alloc-after-prelim/report.jsonl` | 9,639 | `8f2c3e0fa1214dd8f9e4f306702c3393c9c8e15bccb5c0efdd0333879637ea16` |
| `a3/alloc-after-prelim/sites.txt` | 47 | `6fd3392845ae32b3078789e600a739cc949646f5d66d5e1ec3860c9e8a7152fa` |
| `a3/alloc-before/report.jsonl` | 9,674 | `da2d4076079fc353dd49642acd1ec45e9dd36cde8e13678c7b760d8d6d81e2d2` |
| `a3/alloc-before/sites.txt` | 94,291 | `71043d999ddef84bb968088e50eece5720ca05585370031be17cc49d9712ff65` |
| `a3/ci-5de54c5-manual.out` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `a3/ci-5de54c5.out` | 163 | `0ba780c9c630dfd14c83076d79e9e2f5a3a7420f6e3b4408fdf8c5d6b7803430` |
| `a3/ci-96fef43.out` | 1,087 | `2576931c5d5f459b89fafde6fff0bbf0d2898e8cf382bf8d5704a516ac900f67` |
| `a3/commits/1.txt` | 766 | `8bad2d9f004a3a6e582464eeb5c10b788f49431778e8fe3d86ec794f2a109a09` |
| `a3/commits/2.txt` | 1,238 | `f9cdfd4fef1a852ff1c70a52d46302cecf51d7b415329f33edff26cc8270381f` |
| `a3/commits/3.txt` | 459 | `10ae4d9992444e0cfa3e1033f6b148104922d0413886c46298db6eb85cfaaa38` |
| `a3/commits/4.txt` | 368 | `3972ed4d928c83c7c5ed126ef2ba7ad79881397a0240edf3b51bf386c1fe3879` |
| `a3/commits/5.txt` | 130 | `35aeb6f79826fa1eb003d52bfa5c81b8229df13e8a6ca23934eb70f74cd660a1` |
| `a3/commits/lf.txt` | 311 | `849a2b7dd8c8b907abfa39f9b969550c730c970ef8819952cfb16011c57ca455` |
| `a3/controls-1/diffstat.txt` | 505 | `40b15fab77ec9eda4b8bb848ee051fcd1f527fdabe5c8f08e35485e4190fc5ec` |
| `a3/controls-1/engine.log` | 4,564 | `88f9aa2f9678681819ab4b8300676954805bb11a9b2298d6c4efaceed8cea2af` |
| `a3/controls-1/head.txt` | 41 | `3fd8895637b2a973dbc3e640931072147355faf21174964ddc1c22f71842b3fe` |
| `a3/controls-1/runtime/defects.json` | 20,957 | `872b69856e492eac8b10c0ada4c334b732b707fef5fc833f56b8b391de387b46` |
| `a3/controls-1/runtime.log` | 22,024 | `70920ba4f4d694c20075a5885e97d0372066478473ed6c14581412b3fafd7346` |
| `a3/controls-1/serial/serial-defects.json` | 15,260 | `1e06298fb125a864435a83fc09f7f0a974bf7b6bd55f8f1fc5b3000870ad5cb7` |
| `a3/controls-1/serial.log` | 16,293 | `9d362d543c20819184df2709b9147e350649d5d3a310e7e4b30eea618076d19d` |
| `a3/controls-1/timing.txt` | 1,871 | `697a6ac60bc931f0f9e605dd4df9af8c9cd91bddff2ee5457e4546ffbc3bc17f` |
| `a3/controls-2/diffstat.txt` | 480 | `b81b276a9d2e46c437440725386dac72c9047791ca3f99925314286e514206ec` |
| `a3/controls-2/engine.log` | 2,461 | `f4a1e43bdfdb3daab05729dd5f860b5e020991fa31d941f1446eee52b43b51f5` |
| `a3/controls-3/diffstat.txt` | 487 | `39cab1ae8b6026ff902694b8c351ad1360c7f010a88be96b6aeaf953a5687d3e` |
| `a3/controls-3/engine.log` | 8,993 | `b008742b25b53e0869cd036374e63ceb824616b721709c4de0031188252346dc` |
| `a3/gate-3/pyright.txt` | 37 | `6d88a1b220adb7a3d62092b6e38431f0b3fe8babe9864fab90e5849766260332` |
| `a3/gate-3/ruff.txt` | 19 | `82b3e6a6c090a57601d22943bd23fca9218d1031dbe5a7b754092f9a156b4f18` |
| `a3/gate-3/shard-0.log` | 852 | `cdc2d2c2ee63eb72d03aafd323c38793a9b27a04abddbd0b47fc6e31f0e240f8` |
| `a3/gate-3/shard-1.log` | 517 | `2f1b5188516d92448c9ca8e4d52efd2187abbf9756007f6f1f168256abb59af2` |
| `a3/gate-3/shard-2.log` | 2,149 | `720477c6f5c8c859287e00ab40fddd4322cfaf120260314704c0b8e9e1c4b63b` |
| `a3/gate-3/shard-3.log` | 937 | `ccb50596c970e4b1ce4da65a71d0b6adc1251ae72db6876969b97f60a8956ffe` |
| `a3/gate-3/shard-4.log` | 282 | `7ab3910bae43eee3ead778f0774684f2e98c4abb9b2cb6609e92cabf3e77f349` |
| `a3/gate-3/shard-5.log` | 1,581 | `31d77821c314ab5b1b6ae3961e0501cc0db7f91b72bf434a2ce4aad82f94c646` |
| `a3/gate-3/source.txt` | 109 | `1bec936a4031a62b6d001faa0814a809f196661200ba2feb165d58c037df08ec` |
| `a3/gate-3.log` | 251 | `f3b07d84e642ca1169bf508de82b436c32858512b1aca52336bdfad4d58533c8` |
| `a3/hosted/50997183227/jobs.tsv` | 1,634 | `0ea02317d675890c5b792a424173f0042490f49c7cbb3538109b248843d5e0b7` |
| `a3/hosted/50997183227/run.json` | 255 | `1252bef27a4bae647533f43e0bf5475c9ea273149154152904d0ed15351dc945` |
| `a3/hosted/50997183358/jobs.tsv` | 785 | `6b24a849c573247dcbea2d94ae47b5fbb06b4e2ede547de6460470ddafa2bec2` |
| `a3/hosted/50997183358/run.json` | 252 | `1172fb516282c5343cd8edbbe2e8f2e3c7c72b9664eb9319222c715471a80216` |
| `a3/hosted/50997887115/jobs.tsv` | 1,610 | `841ff1ab994294e24f3e7d807458b8fdb8dfc4e56c569f033c7a29b0e71d27d0` |
| `a3/hosted/50997887115/run.json` | 253 | `09a1ff63752440de33f517f16aa5b687d61ba221e620ba1c38781bda7bb0b1a8` |
| `a3/hosted/50997887232/jobs.tsv` | 785 | `ebb577111508937ec48113e67cfc328672c8fa6037808154c53c454550481ce2` |
| `a3/hosted/50997887232/run.json` | 252 | `1797657f152a0528ac519be36c82bc13b8d10504b1f598d26f7740932a088e4d` |
| `a3/hosted/51003507184/jobs.tsv` | 1,264 | `3a5621e2734c3d9877390095e780b277e79052ed485aa2796341c5a99eb61086` |
| `a3/hosted/51003507184/run.json` | 265 | `e807e884235a7baae9c0755396dfe71e4a07ef01303a0fcf436c459af1f32f05` |
| `a3/hosted/51003512488/jobs.tsv` | 2,087 | `7eab8ca239a0dccf50a43ff0810853bfcd9db05208ad4f667610fd2dfd6156ec` |
| `a3/hosted/51003512488/run.json` | 265 | `301e89112910f4ce6ff256935dc7714e0717b1549e448802763523f1042892e1` |
| `a3/hosted/counts.txt` | 2,241 | `33fe89db063389a632abfda3c0d0b056b99f910d129a03be2cf04e482b331383` |
| `a3/perf/a2-1-after.txt` | 410 | `b5e13592aa8494f9ee3c416b90076a1e9b9bbf605e4e7900a93fb4dd3312b90e` |
| `a3/perf/a2-1-before.txt` | 439 | `4c082e04494da192e204ea1f9a08021e0ae8100e69d38b59b94ef5073db26664` |
| `a3/perf/a2-1-capture.json` | 17,867 | `c446acee1f57909062d0a278ed4b5cef147ab09b523f02e1033edbd44232427b` |
| `a3/perf/a2-1-capture.log` | 3,086 | `1f4fc58fd93131842d429f97d26573d02e4bece5f340b9b5fab4d616982dbf81` |
| `a3/perf/a2-2-after.txt` | 417 | `a14ada3bcb05502b92930d7296b0677e7d1e0c3e785149ddfdba2828209180c8` |
| `a3/perf/a2-2-before.txt` | 415 | `bffa89ba6d330b1120780b0a0ac190f01849070dfd1be4dea32f77482101dabe` |
| `a3/perf/a2-2-capture.json` | 17,861 | `7018ad43dcbc4d6b7c5e14b4834bd289ebe666537c0eb9ddf3ad20e36b10e07e` |
| `a3/perf/a2-2-capture.log` | 3,066 | `2f52a0520cb943bee8a14dcc527626061012b768a5ff5b97dc784985e3c9b61c` |
| `a3/perf/a2-3-after.txt` | 386 | `8ae5700c9656ea55e103cdd98f159347b1d2f53cebe3b4b150a8a4960eba5ec8` |
| `a3/perf/a2-3-before.txt` | 386 | `a315486e7057aa8bb687b59e16bb5d64384576856d1da2788c6640f5874e1deb` |
| `a3/perf/a2-3-capture.json` | 17,886 | `94579434fe6e9d4cd368bf9091dfdd1f1f9fa6eb17420a2c7d0478f15d16c3a4` |
| `a3/perf/a2-3-capture.log` | 3,079 | `aa1c6ce21ff96f2bdd15cf91d5fca7bfd6026641b0db9391d1fd89fb83693ea0` |
| `a3/perf/a2-runtime-after.txt` | 526 | `22d697cba2ff8251ef497940c4d0b8b2a43eadc99bf8f622fcb27f4cadcc3956` |
| `a3/perf/a2-runtime-before.txt` | 704 | `ef980c1a4855b08c465f1511f30dd3e5c93fa629ea4b24ae69e919be93b9b083` |
| `a3/perf/a2-runtime-interrupted-by-vm-restart.log` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `a3/perf/a2-runtime.json` | 147,752 | `0c087e09930baa983314b026b3a26e04d351c54c7613bb6d966728795ced26ad` |
| `a3/perf/a2-runtime.log` | 5,813 | `363cb953e186bb5e1b1086f0433a99b704a0aac96121c6d05d3da87c02017e24` |
| `a3/perf/a3-1-after.txt` | 415 | `bffa89ba6d330b1120780b0a0ac190f01849070dfd1be4dea32f77482101dabe` |
| `a3/perf/a3-1-before.txt` | 448 | `3568f20f86db5d6ce5ae08cf09ed25da71993555fa9c3487f90eef2a6c1e2393` |
| `a3/perf/a3-1-capture.json` | 17,885 | `2ad37ce351a01b8cbae81954c34ec041efe1c053f724e4ce6d004b0de365056a` |
| `a3/perf/a3-1-capture.log` | 3,116 | `97b125e2278bd1b8060b1eb01bb65b7c90e3d5efba95e4632a30b3516db2d2d8` |
| `a3/perf/a3-2-after.txt` | 492 | `267b705d09fdacf2fab264e470aa729ac48f96c8892dc8b620c29d0fa7ee7252` |
| `a3/perf/a3-2-before.txt` | 454 | `d155e58235e946e9060168f95b82a9042e14d2a9677cf625bb80bb6f85f1a035` |
| `a3/perf/a3-2-capture.json` | 17,930 | `c247de9269e35ac653581d07be10a9e132e321d19c8133b961c9e05c9521c094` |
| `a3/perf/a3-2-capture.log` | 3,117 | `dfb0180a664b3975879e981fdbb417e58a17b2b9826bc8f1a56bb62c5c8ce09a` |
| `a3/perf/a3-3-after.txt` | 386 | `36817ebf4d67c576f59468740b568f031ac2060acfbbefa9700b9c88e04a2faf` |
| `a3/perf/a3-3-before.txt` | 386 | `f470e6a8fa44fdf8f1437258fb0438c91a3f8c819dc88a665ea4bcb4ee486edf` |
| `a3/perf/a3-3-capture.json` | 17,904 | `c30f627f64c6fb132454d6aa3df53f741a27e87de171dee7847ca1ce26d25975` |
| `a3/perf/a3-3-capture.log` | 3,103 | `a3672c9335aadd67516296168af76ed062b49cd03c20e98e128919d997f6d427` |
| `a3/perf/a3-runtime-after.txt` | 694 | `d3d70958275bcd61ee2eb4c9a89629e304fcdf4c361aebdf103f35df1c755fc0` |
| `a3/perf/a3-runtime-before.txt` | 526 | `0a27b4fff340333a37c9d89f9c6b5ae71f767b6f75df3c2bf67a4eda7cec9374` |
| `a3/perf/a3-runtime.json` | 148,282 | `c6f1626ca19b51fcc7b53fa5e61c8c2ee39afb970b6ce80786eed9fd725dce90` |
| `a3/perf/a3-runtime.log` | 5,831 | `9c1c5a218f1913e9ea68f9660783fdd8ae71bea3c746733d6eafcc0215f4e60e` |
| `a3/perf/notes.txt` | 217 | `87b6161d9983b6a63a5907fab5f99d71df3ddfb2498e81f1ea5d1ea0d9399f3f` |
| `a3/perf/pooled.txt` | 1,872 | `f1bd31f6bc3dff80a1577a3fdcfb006f8e4429f184d5bc7e0e81ff177e9088a6` |
| `a3/perf/sources.txt` | 503 | `919c80e41dcdd86fe20d43ea422d04e4eeb147b0a2091b70c93a664c94e1fdef` |
| `a3/perf-extra.out` | 87 | `4b49debfdccbb40d1618e160efa2336ef89e56d4f741e145acf5215060b0e7d2` |
| `a3/perf.out` | 80 | `fcb019beb03182718d13370afcc3f2ca402fa8ec743987b5171568fc3f57a924` |
| `a3/room-check/run1.log` | 138 | `ead5162dfc879941fe78680807eae7b74645831835f3252d9428a0f9af1e9c84` |
| `a3/room-check/run2.log` | 138 | `ead5162dfc879941fe78680807eae7b74645831835f3252d9428a0f9af1e9c84` |
| `a3/room-check/run3.log` | 138 | `ead5162dfc879941fe78680807eae7b74645831835f3252d9428a0f9af1e9c84` |
| `a3/room-check/run4.log` | 138 | `ead5162dfc879941fe78680807eae7b74645831835f3252d9428a0f9af1e9c84` |
| `a3/room-check/run5.log` | 138 | `ead5162dfc879941fe78680807eae7b74645831835f3252d9428a0f9af1e9c84` |
| `a3/sangate-3.out` | 899 | `b87ac6552e5974a2ca8fceee6fac0dae12ea535d950163bd8eb48c9b578601aa` |
| `a3/sanitizers-3/engine.log` | 1,756 | `6efe386db339e79b887b8e566cc4b9b6bcaabfe469818e90b9f2d7f2ee854e5a` |
| `a3/sanitizers-3/runtime/asan-allocation.log` | 13,786 | `626369faf4ab303e90746a3f056af8c4b0d3c46ba890e2b766bf9e490627173f` |
| `a3/sanitizers-3/runtime/asan-check.log` | 545 | `6057bfb86bc4300be27613c18ff0487e76be3d35bc1b1997494fdc02a2c88fc8` |
| `a3/sanitizers-3/runtime/asan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `a3/sanitizers-3/runtime/asan-program.log` | 1,109,307 | `12060136d964e8a50f54863f9f33914760fb48a6d2f35bdada6be252d5b402c7` |
| `a3/sanitizers-3/runtime/asan-serial.log` | 363 | `362ec4b56c457d807f72178ce07a53ac4e1ccaa8ceb090bb1bae5022c0eb2f49` |
| `a3/sanitizers-3/runtime/asan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `a3/sanitizers-3/runtime/asan-tests.log` | 431 | `dce5a8c803d33a93d7ea8125b1a8da010e66244f2ae1176e61324ee5b7882600` |
| `a3/sanitizers-3/runtime/control-address.log` | 5,347 | `f8110bc9655d77691718e295e5a061a7f6b6cb9ae9d0d257f0d41b5317b02b88` |
| `a3/sanitizers-3/runtime/control-thread.log` | 9,949 | `85d430ae4ac6b9bdb89442481a580e150394eda98b39cee0fa2dc1899c37e507` |
| `a3/sanitizers-3/runtime/control-undefined.log` | 1,806 | `5d62a01aa90c946ff877c540fc234c5d5353488ab2edad568f39502cc9ffe64e` |
| `a3/sanitizers-3/runtime/sanitizers.json` | 595 | `0050dbeed556004a171a086709812791531bb88a723084d903c216cf3876f176` |
| `a3/sanitizers-3/runtime/tsan-allocation.log` | 13,786 | `abcc9c51a72637dd79aa97d77064f582b77600dd39a704c4d3520280ed34f2c0` |
| `a3/sanitizers-3/runtime/tsan-check.log` | 545 | `6057bfb86bc4300be27613c18ff0487e76be3d35bc1b1997494fdc02a2c88fc8` |
| `a3/sanitizers-3/runtime/tsan-consumer.log` | 36 | `635b73451b729671521b1ac8ad7b6fd152bbfdc5b618e286324803c0aafa7849` |
| `a3/sanitizers-3/runtime/tsan-program.log` | 1,109,308 | `f3572c0e6fdc6394fd2614c14240a08cbcb739bc37a086be96d0746ec1af1366` |
| `a3/sanitizers-3/runtime/tsan-serial.log` | 363 | `a071ad72e5bf046475ec388d0b7643f87494292074b5f27ec32b7a2c64f3706a` |
| `a3/sanitizers-3/runtime/tsan-serial_differential.log` | 28 | `ef359f95b2055555a9c043699d33406ff07a6fe7486ef4a0e3a1ec101eba6505` |
| `a3/sanitizers-3/runtime.log` | 3,706 | `344b503d236b332484487d283898e137d9fda7d07697077f8cb03c068f78352e` |
| `a3/storage-samples.txt` | 66 | `93183a6dd74e10af8889c7a613b90813a0ad42f9dda44b17b3cf8835b73194fc` |
| `a3/vm-restart-0745/boot.txt` | 20 | `94a39d36712045c4e545da1cacab6fabbfa665d1901bf10857d075e5733fdcc1` |
| `a3/vm-restart-0745/dmesg.txt` | 33,557 | `a1713876d208a4820702148ef07d7dd13930ae14cb1a6cf9ee86cc30456e1dfb` |
| `a3/vm-restart-0817/boot.txt` | 20 | `ae044d9d30e0e3cc042524d5ac207861cf0eedd110b14100c4a3fb20f3730d1c` |
| `a3/vm-restart-0817/dmesg.txt` | 35,577 | `fb20c710044a90ec10dd3b93f0ce58ea99936d40f814451089e5e42021a0466f` |
