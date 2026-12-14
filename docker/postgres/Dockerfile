# Postgres with this app's access rules and first-run setup baked in, so a stack needs no files
# from this folder (Portainer's web editor can't mount them).
FROM postgres:18.7-trixie
COPY pg_hba.conf /etc/postgresql/pg_hba.conf
COPY --chmod=755 init.sh /docker-entrypoint-initdb.d/init.sh
CMD ["postgres", "-c", "hba_file=/etc/postgresql/pg_hba.conf"]
