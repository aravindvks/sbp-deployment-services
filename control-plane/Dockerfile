# SBP-DS control plane and its web console, one image. Build from the repository root:
#   ./gradlew :control-plane:bootJar && docker build -f control-plane/Dockerfile -t <registry>/sbp-ds-control-plane:<version> .
FROM node:20-alpine AS console
WORKDIR /console
COPY console/package.json console/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY console/ ./
RUN npm run build

FROM eclipse-temurin:21-jre
RUN useradd --system --uid 10001 sbpds
WORKDIR /app
COPY control-plane/build/libs/control-plane-*.jar app.jar
COPY --from=console /console/dist /app/console
USER 10001
EXPOSE 8080
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-jar", "/app/app.jar"]
