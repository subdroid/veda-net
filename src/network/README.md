# VANet network

One shared Docker network (`vanet-network`) that the services join, so they can reach each other by container name (for example `veda-extraction`, `veda-neo4j`).

Compose can't create a network on its own without a service, so it is created by a script:

```bash
bash network/create_network.sh
```

Each service's compose file declares it as `external`, so create the network before starting anything. `launch_vanet.sh` does this for you.

Note: `docker system prune -a -f` removes unused networks, so create it after any prune.
