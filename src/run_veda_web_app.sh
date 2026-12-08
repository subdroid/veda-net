# Run the veda-net web app locally. Ctrl+C stops it and removes the container.
cd web
docker build -t vanet-web .
docker rm -f vanet-web >/dev/null 2>&1 || true
docker run --rm --name vanet-web --network vanet-network -p 3000:80 vanet-web