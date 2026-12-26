FROM node:22-alpine AS builder
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
EXPOSE 80
COPY --from=builder /app/build /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf


# Copy .env file to container
WORKDIR /usr/share/nginx/html
COPY .env .

# Add bash for running the environment setup script
RUN apk add --no-cache bash

# Copy and make the environment setup script executable
COPY env.sh .
RUN chmod +x env.sh

# Start Nginx server and run environment setup script
CMD ["/bin/bash", "-c", "/usr/share/nginx/html/env.sh && nginx -g 'daemon off;'"]