# Spatially blocked split

Block size 0.5 deg, 796 blocks, 82,280 tile groups, buffer 1.4 km, seed 42

## Tiles and boxes

               tiles  boxes  CFCBK   FCBK  Zigzag
split_spatial                                    
excluded         662    555     22    276     257
test           16782  14324    444   7739    6141
train          80010  68354   2121  36858   29375
val            16846  14415    443   7781    6191


## Unique kilns

split_spatial
train       42203
test         8921
val          8799
excluded      342


Every kiln is in exactly one split (checked). `excluded` = evaluation tiles within the buffer of training imagery; they are not used for training or evaluation.

## Old vs new split (tiles)

split_spatial  excluded   test  train    val
split                                       
test                100   2731  12922   2739
train               415  10464  50459  10518
val                 147   3587  16629   3589

