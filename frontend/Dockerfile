FROM node:22-alpine
WORKDIR /app
COPY package.json ./
# No lockfile is committed yet (the scaffold was written without registry access).
RUN npm install
COPY . .
RUN npm run build
EXPOSE 3000
CMD ["npm", "run", "start", "--", "--hostname", "0.0.0.0"]
