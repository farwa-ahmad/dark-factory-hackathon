FROM python:3.12-slim
WORKDIR /app
COPY server.py validation.py fleet.py journal.py planner.py versions.py dashboard.html ./
RUN mkdir /data && chown 10001:10001 /data
ENV PORT=8080 HOST=0.0.0.0 EXPOSURE_DB=/data/fleet.db
USER 10001:10001
EXPOSE 8080
CMD ["python", "-B", "-u", "server.py"]
