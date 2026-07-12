# Spring Boot · 鉴权/配额/网关（多阶段构建）
# --- 构建阶段：用 Maven 打 jar ---
FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /build

# 国内加速：Maven 走阿里云仓库
COPY settings-aliyun.xml /root/.m2/settings.xml

# 先拉依赖（利用缓存）
COPY pom.xml .
RUN mvn -q -e -B dependency:go-offline

COPY src ./src
RUN mvn -q -B clean package -DskipTests

# --- 运行阶段：只带 JRE + jar ---
FROM eclipse-temurin:17-jre
WORKDIR /app
COPY --from=build /build/target/*.jar app.jar

EXPOSE 8080
ENTRYPOINT ["java", "-jar", "app.jar"]
