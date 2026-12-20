import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { RouterModule, Routes } from "@angular/router";
import { IonicModule } from "@ionic/angular";
import { SharedModule } from "src/app/shared/shared.module";
import { PlantCanvasComponent } from "./components/canvas/plant-canvas.component";

const routes: Routes = [
    {
        path: "",
        component: PlantCanvasComponent,
    },
];

@NgModule({
    imports: [CommonModule, IonicModule, SharedModule, PlantCanvasComponent, RouterModule.forChild(routes)],
})
export class PlantDesignerModule {}
