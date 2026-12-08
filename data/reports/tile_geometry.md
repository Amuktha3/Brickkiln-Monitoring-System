# Tile geometry calibration

Cross-tile duplicate pairs used: 58,206

Global fit: east 8.955 m/px, north 10.069 m/px; as a fraction of 10·cos(lat): east 1.007, north 1.134 (1.000 = Web Mercator)

## Fit by latitude band

lat_band  pairs_e  fit_east_m_per_px  fit_north_m_per_px  mercator_predicts  flat_predicts
   21-23     1680              9.309              10.068              9.272           10.0
   23-25     4544              9.204              10.072              9.135           10.0
   25-27     9600              9.060              10.069              8.988           10.0
   27-29     4669              8.902              10.069              8.829           10.0
   29-31     4437              8.730              10.069              8.660           10.0
   31-33     3125              8.558              10.069              8.480           10.0
   33-35      659              8.363              10.068              8.290           10.0
   35-37      106              8.093              10.071              8.090           10.0


## Candidate models

     model  median_dup_pair_dist_m  share_dup_pairs_within_20m  unique_kilns_40m
    flat10                    37.7                       0.385             71066
  mercator                    48.8                       0.322             75256
    degree                     7.1                       0.865             60265
degree_fit                     1.1                       0.866             60265


**Best model: degree_fit** (published unique kilns: 62,671)
