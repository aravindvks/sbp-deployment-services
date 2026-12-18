# SBP-DS control plane. Build from the repository root:
#   ./gradlew :control-plane:bootJar && docker build -f control-plane/Dockerfile -t <registry>/sbp-ds-control-plane:<version> .
FROM eclipse-temurin:21-jre
RUN useradd --system --uid 10001 sbpds
WORKDIR /app
COPY control-plane/build/libs/control-plane-*.jar app.jar
USER 10001
EXPOSE 8080
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-jar", "/app/app.jar"]
