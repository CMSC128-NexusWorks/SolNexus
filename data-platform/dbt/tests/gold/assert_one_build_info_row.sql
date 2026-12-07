-- gold.build_info describes one snapshot, so it holds exactly one row. A row returned is a failure.
select count(*) as rows_found from {{ ref('build_info') }} having count(*) <> 1
