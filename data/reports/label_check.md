# Label check

Tiles 114,300; label files found 114,300; boxes 97,648

- tiles that should have boxes but the label file is empty: **0**
- tiles that should be empty but have boxes: **0**
- boxes with corners outside the image: **0**
- degenerate boxes (shortest side < 2 px = 20 m): **29**
- huge boxes (longest side > 60 px = 600 m): **0**

Box size per class (pixels; 1 px ~ 10 m). Real kilns are roughly 10-25 px long:

       short_px                                      long_px                                         area_px                                           
          count mean  std  min   5%  50%  95%   max    count  mean  std  min   5%   50%   95%   max    count  mean   std   min    5%   50%   95%    max
class                                                                                                                                                  
CFCBK    3030.0  7.1  1.2  3.1  5.2  7.1  9.0  12.6   3030.0   7.9  1.3  3.5  5.7   8.1  10.0  13.0   3030.0  57.4  18.6  11.0  29.4  57.2  87.5  159.9
FCBK    52654.0  4.9  0.7  1.4  3.8  4.8  6.1   9.8  52654.0  10.4  1.6  3.0  8.1  10.3  13.3  21.5  52654.0  51.2  13.8   4.2  32.1  49.3  76.7  156.0
Zigzag  41964.0  4.9  0.9  1.1  3.6  4.8  6.6  12.0  41964.0   9.9  1.8  3.0  7.6   9.6  13.3  31.0  41964.0  49.8  16.9   4.5  29.3  46.2  81.4  210.0


If the conversion were broken you would see many out-of-image or degenerate boxes, or empty label files for tiles that have kilns. Small numbers mean the problem is label noise in the source dataset.
