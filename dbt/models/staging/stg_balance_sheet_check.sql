select
    cast(ticker as varchar)        as ticker,
    cast(fiscal_year as integer)   as fiscal_year,
    cast(gap_ratio as double)      as gap_ratio,
    cast(passed as boolean)        as passed
from {{ source('raw', 'balance_sheet_check') }}
