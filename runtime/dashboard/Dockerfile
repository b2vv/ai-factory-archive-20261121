FROM scratch
COPY factory-dashboard /factory-dashboard
ENV HOME=/nonexistent
USER 501:20
ENTRYPOINT ["/factory-dashboard"]
CMD ["-container","-workspace","/inputs/workspace","-courses","/inputs/courses","-cargo","/inputs/cargo","-cassiopeia","/inputs/cassiopeia","-dg","/inputs/dg","-feed","/inputs/feed"]
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s CMD ["/factory-dashboard","-probe"]
