# Prueba de instalación en una VM limpia (Proxmox)
Procedimiento para validar un bundle en un entorno real **sin internet**:

1. **Crear la VM** (Proxmox → *Create VM*): Debian 13 o Ubuntu 24.04 netinst/cloud image, 4 vCPU, 8 GB RAM,
   disco de 40 GB, red en un bridge de su red de gestión (ej. `vmbr0`).
2. **Instalar el SO y Docker mientras la VM tiene internet** (solo para preparar la VM; zt-nms no lo necesita):
   ```bash
   sudo apt update && sudo apt install -y docker.io docker-compose-v2   # Debian 13 / Ubuntu 24.04
   sudo systemctl enable --now docker
   docker compose version
   ```
3. **Tomar un snapshot** de la VM (Proxmox → *Snapshots* → `limpia-con-docker`): permite repetir la prueba desde cero.
4. **Cortar internet** de la VM: en Proxmox → *Firewall* de la VM, activar con política de salida `DROP` y permitir
   solo su subred de gestión; o quitar la puerta de enlace (`sudo ip route del default`). Verifique:
   `curl -m 5 https://example.com` debe fallar.
5. **Copiar el bundle** desde su equipo: `scp dist/zt-nms-X.Y.Z-offline.tar.gz* usuario@<ip-vm>:~`.
6. **Instalar**: [INSTALL.md](INSTALL.md), sección 2.3 (paquete sin conexión). Anote la contraseña temporal si usó `--non-interactive`.
7. **Verificar** desde su navegador: `http://<ip-vm>:8480/` → ingreso y cambio de contraseña; crear un usuario
   de cada rol y entrar con cada uno (lectura no ve *Usuarios* ni puede subir documentos); subir un manual PDF
   (y uno escaneado) y buscar una palabra de una página concreta; importar un ZIP de MIBs del fabricante;
   *Respaldos* → *Respaldar ahora*; *Auditoría* muestra lo hecho; *Acerca de* muestra la versión y
   "migraciones al día"; `curl http://<ip-vm>:8480/health/ready`.
8. **Probar la actualización**: copie un bundle más nuevo, ejecute `sudo ./install.sh` desde él y confirme que
   usuarios y documentos siguen ahí, que *Acerca de* muestra ambas versiones en el historial y que existe el
   respaldo en `/opt/zt-nms/backups/`.
9. **Probar la restauración**: copie un respaldo de *Respaldos* y `.env` fuera de la VM, vuelva al snapshot y
   siga «Recuperar en un servidor nuevo» ([INSTALL.md](INSTALL.md), sección 6).
10. Para repetir desde cero: *Rollback* al snapshot `limpia-con-docker`.
